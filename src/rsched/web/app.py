"""The application factory: one FastAPI app holding the API, the live streams, the console's files
and the scheduler, so one process serves everything.

Every handler and dependency is module-level and reads its app from `request.app.state`: FastAPI
caches callables process-wide, so one that closed over an app would keep that app alive.
"""

from __future__ import annotations

import logging
import mimetypes

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from rsched.config import ServerConfig, load_server_config
from rsched.config.store import ConfigFileMissingError
from rsched.daemon.events import EventBus
from rsched.daemon.llm_tasks import TaskCenter
from rsched.daemon.runner import Runner
from rsched.daemon.scheduler import Scheduler
from rsched.readmodels.search import SearchIndex

from . import middleware, routers
from .auth import require_auth
from .files.card import FileChecks, KeptVerdicts
from .lifespan import make_lifespan
from .live import ioload
from .machine.viewers import Viewers
from .screens.passes import ScreenPasses
from .system import guides, skew
from .system.console import STATIC_DIR, VENDOR_DIR

log = logging.getLogger("rsched.web")


def create_app(server: ServerConfig | None = None, *, with_scheduler: bool = True) -> FastAPI:
    """The app over `server`, or over the instance's own config when none is given. Everything the
    process needs until it exits is imported by the time this returns (see `lifespan`).
    """
    if server is None:
        server, problems = load_server_config()
        for problem in problems:
            log.warning("config: %s", problem)
    app = FastAPI(title="routine-scheduler", lifespan=make_lifespan(with_scheduler=with_scheduler))
    _attach_state(app, server)
    routers.include_api_routers(app, [Depends(require_auth)])
    app.add_exception_handler(ConfigFileMissingError, _config_file_missing)
    middleware.install(app)
    _mount_files(app)
    return app


def _attach_state(app: FastAPI, server: ServerConfig) -> None:
    """Everything a handler, a background task or the shutdown reads from `app.state`, apart from
    what the timing middleware keeps for itself.
    """
    state = app.state
    state.server = server
    state.bus = EventBus()
    state.llm_tasks = TaskCenter(state.bus)
    state.runner = Runner(server, state.bus, state.llm_tasks)
    state.scheduler = Scheduler(server, state.runner, state.bus)
    state.search = SearchIndex(server)    # this process is the index's one writer
    # The build this PROCESS is, read once: `/static` is served live from a checkout that can move
    # under it, and /api/status compares the two.
    state.build = skew.read_stamp(server.source_repo)
    ioload.attach_state(app)
    # Row stats have a pool of their own, so a stuck network share never holds a stream's thread.
    state.file_checks = FileChecks()
    state.file_verdicts = KeptVerdicts(state.file_checks)
    # Two credentials, never one store: a stream ticket opens one socket once, a screen pass one
    # relayed screen for as long as it lasts.
    state.stream_tickets = {}    # ticket -> monotonic expiry
    state.screen_passes = ScreenPasses()
    state.machine_viewers = Viewers()


def _config_file_missing(_request: Request, exc: Exception) -> JSONResponse:
    """A settings save that found no config.yaml to rewrite is a 500 saying so."""
    return JSONResponse({"detail": str(exc)}, status_code=500)


def _mount_files(app: FastAPI) -> None:
    """The static trees. None is token-gated: only `/api` holds anything private."""
    # The engine image's mime table lacks it, and a strict browser refuses a font served as text.
    mimetypes.add_type("font/woff2", ".woff2")
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    # Vendored third-party code, on a path of its own because nothing the console loads in its own
    # origin lives here: only the sandboxed live-artifact frame fetches it. `check_dir=False`, here
    # and below, lets the app boot before the directory exists.
    app.mount("/vendor", StaticFiles(directory=VENDOR_DIR, check_dir=False), name="vendor")
    app.mount("/docs", StaticFiles(directory=guides.docs_out_dir(), check_dir=False, html=True),
              name="docs")
