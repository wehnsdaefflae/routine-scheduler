"""What runs beside the served app: the background tasks a start launches, and the shutdown that
stops them and records the exit.

Nothing here is imported late. A deploy replaces the files under the running daemon, so a module
first imported on the way out would be the NEW one, loaded against the old packages in memory; the
ImportError would cost the shutdown everything after it. `tests/daemon/test_shutdown_imports.py`
holds every module the daemon loads to that.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import AbstractAsyncContextManager
from typing import Any

from fastapi import FastAPI

from rsched.config import ServerConfig
from rsched.daemon import push, restart
from rsched.daemon.llm_tasks import DaemonSink
from rsched.daemon.watches import boot_checklist, util_stats_snapshot
from rsched.endpoints.instrument import set_sink
from rsched.engine.assists import restart_hook
from rsched.readmodels import warmer
from rsched.readmodels.search import maintainer
from rsched.utils import library

from .live.ioload import install_pool
from .routines import drains
from .system import guides

log = logging.getLogger("rsched.web.appwiring")   # the name the daemon's log carries


def make_lifespan(
        *, with_scheduler: bool) -> Callable[[FastAPI], AbstractAsyncContextManager[None]]:
    """The app's startup and shutdown. `with_scheduler=False`, or RSCHED_NO_SCHEDULER in the
    environment, serves without starting anything the daemon does by itself.
    """
    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Sized and named here, the first point with a running loop: the live-stream ceiling is
        # derived from the size, and a thread dump can name only a named thread.
        app.state.io_pool = install_pool()
        _bootstrap_library(app.state.server)
        # Every instrumented model call runs in a worker thread and reports to this loop.
        set_sink(DaemonSink(app.state.llm_tasks, asyncio.get_running_loop()))
        tasks = _start_tasks(
            app, scheduling=with_scheduler and not os.environ.get("RSCHED_NO_SCHEDULER"))
        yield
        _record_exit(app)
        set_sink(None)
        for task in reversed(tasks):
            await _stop(task)
        await app.state.machine_viewers.close()
        _close_pools(app)

    return lifespan


def _bootstrap_library(server: ServerConfig) -> None:
    """Clone or create the library repo and the directories the console writes into. A failure is
    logged, never fatal: the console is where it gets repaired.
    """
    try:
        library.ensure_library(server.libraries_home, remote=server.libraries_remote)
        server.rules_home.mkdir(parents=True, exist_ok=True)
        server.permissions_home.mkdir(parents=True, exist_ok=True)
    except Exception as exc:
        log.warning("library bootstrap %s: %s", server.libraries_home, exc)


def _start_tasks(app: FastAPI, *, scheduling: bool) -> list[asyncio.Task]:
    """Launch every background task, in the order the shutdown undoes."""
    state = app.state
    server, bus = state.server, state.bus
    tasks = [_observed("help guides", asyncio.to_thread(guides.ensure_docs, server.source_repo))]
    if scheduling:
        tasks += [
            _observed("scheduler", state.scheduler.run_forever()),
            _observed("read-model warm",
                      warmer.bus_listener(server, bus, ready=state.scheduler.booted)),
            # Asks this process's own port, so it belongs to a real daemon alone.
            _observed("post-deploy checklist", boot_checklist.after_boot(server)),
        ]
    tasks += [
        _observed("web-push listener", push.bus_listener(server, bus)),
        _observed("util-stats snapshot watch", util_stats_snapshot.bus_listener(server, bus)),
        # The two drains land config through the validated writer, which only the web layer holds;
        # started here, the scheduler's tick needs to import nothing from it.
        _observed("config auto-apply drain", drains.maintain_auto_applies(app)),
        _observed("held settings-accept drain", drains.maintain_held_accepts(app)),
        _observed("search maintainer", maintainer.maintain(state.search)),
    ]
    return tasks


def _observed(name: str, work: Coroutine[Any, Any, Any]) -> asyncio.Task:
    """Start one task and log it the moment it dies: unobserved, a dead scheduler would leave a
    console that goes on serving while nothing ever fires.
    """
    def report(task: asyncio.Task) -> None:
        if not task.cancelled() and (exc := task.exception()) is not None:
            log.critical("background task %r died: %s", name, exc, exc_info=exc)

    task = asyncio.create_task(work)
    task.add_done_callback(report)
    return task


async def _stop(task: asyncio.Task) -> None:
    """Cancel one task and wait for it. The exception of one that had already died was logged then;
    raised again here it would leave every task after it running into a closed loop.
    """
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError, Exception):
        await task


def _record_exit(app: FastAPI) -> None:
    """Leave the exit's mark for the next boot, and a line for each run this exit cuts. First in the
    shutdown, while the runner still knows which engines go down with it; every graceful exit passes
    here, an ungraceful kill runs no Python and rightly leaves neither.
    """
    server = app.state.server
    restart.mark_graceful_exit(server)
    restart_hook.at_daemon_exit(server, app.state.runner.active.values(),
                                "external shutdown (SIGTERM)")


def _close_pools(app: FastAPI) -> None:
    """Close the search index and the thread pools, whose users have all stopped. No pool is waited
    for: a thread stuck in an SSH call or a network stat must not hold the exit.
    """
    state = app.state
    state.search.shutdown()
    state.file_verdicts.shutdown()     # its jobs submit to the pool below: stop first
    state.file_checks.shutdown()
    if state.io_pool is not None:
        # Explicit, because the threads of a pool nobody shuts down outlive the app.
        state.io_pool.shutdown(wait=False, cancel_futures=True)
        state.io_pool = None
