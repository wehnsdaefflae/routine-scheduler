"""`rsched daemon`: the ordered boot of a live instance, then the web app and scheduler.

The order is the contract: the config exists before it is loaded, the library repo before the
seed syncs fill it, and the syncs finish before the app serves.
"""

from __future__ import annotations

import argparse
import logging
import os

from rsched.daemon.migrate_stranded_answers import run_migration as refile_stranded_answers
from rsched.library import bootstrap, seed_declarations
from rsched.library.seed_assists import sync_seed_rule_assists
from rsched.utils.library import ensure_library

from . import instance

log = logging.getLogger("rsched")

#: The one log line shape: the daemon's own log, and an engine process's stderr, which the
#: daemon scans for `WARNING`/`ERROR` to re-emit after a clean finish — so the level name has to
#: be in the line.
LOG_FORMAT = "%(asctime)s %(name)s %(levelname)s %(message)s"

#: How long a shutdown waits for open requests. The console's WebSocket streams never close on
#: their own, so an unbounded wait would hang every restart.
SHUTDOWN_GRACE_S = 10


def cmd_daemon(_args: argparse.Namespace) -> int:
    """Boot the instance and serve until told to stop."""
    # deferred: the web stack is needed by this command alone, and every engine process loads
    # this module
    import uvicorn

    from rsched.web.app import create_app

    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT)
    bootstrap.ensure_config()   # a fresh deploy gets a config with tokens, so the API is not open
    server, problems = instance.read_config()
    homes = {"libraries_home": server.libraries_home, "routines_home": server.routines_home}
    # A container's library is an empty bind mount at first boot, and the util sync installs
    # only into an existing `utils/`. Never fatal, exactly as in the web lifespan.
    try:
        ensure_library(server.libraries_home, remote=server.libraries_remote)
    except Exception as exc:
        log.warning("library bootstrap %s: %s", server.libraries_home, exc)
    bootstrap.sync_seed_utils(**homes)
    bootstrap.sync_seed_library_docs(**homes)
    # Entry by entry: the file sync above only adds files, so it cannot carry an `assists:` entry
    # into a rule the library already has. What no sync could carry is then reported.
    sync_seed_rule_assists(**homes)
    seed_declarations.report(**homes)
    bootstrap.adopt_library_edits(**homes)   # out-of-band edits get history
    # MIGRATION(expires=2027-02-15): answers a recipe-revision leg consumed before it stopped
    # doing so come back as HELD decisions the operator delivers or settles.
    refile_stranded_answers(server)
    for line in problems:
        log.warning("config: %s", line)
    # Environment overrides, so a container can bind the LAN and remap the port without editing
    # the mounted config.
    host = os.environ.get("RSCHED_BIND") or server.bind
    port = int(os.environ.get("RSCHED_PORT") or server.port)
    uvicorn.run(create_app(server), host=host, port=port, log_level="warning",
                timeout_graceful_shutdown=SHUTDOWN_GRACE_S)
    return 0


def add_parser(sub: argparse._SubParsersAction) -> None:
    """Register `daemon`."""
    parser = sub.add_parser("daemon", help="run the scheduler (systemd runs this)")
    parser.set_defaults(fn=cmd_daemon)
