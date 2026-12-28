"""`rsched daemon`: the ordered boot of a live instance, then the web app and scheduler.

The order is the contract: the config exists before it is loaded, the library repo before the
seed syncs fill it, and the syncs finish before the app serves.
"""

from __future__ import annotations

import argparse
import logging
import os

from rsched.config import first_boot, machine_migration, retired_setting
from rsched.fleet import jobs_migration
from rsched.git import ownview
from rsched.library import seed_declarations, seed_sync
from rsched.utils.library import ensure_library

from . import instance

log = logging.getLogger("rsched")

#: How long a shutdown waits for open requests. The console's WebSocket streams never close on
#: their own, so an unbounded wait would hang every restart.
SHUTDOWN_GRACE_S = 10


def cmd_daemon(_args: argparse.Namespace) -> int:
    """Boot the instance and serve until told to stop."""
    # deferred: the web stack is needed by this command alone, and every engine process loads
    # this module
    import uvicorn

    from rsched.web.app import create_app

    logging.basicConfig(level=logging.INFO, format=instance.LOG_FORMAT)
    first_boot.ensure_config()   # a fresh deploy gets a config with tokens, so the API is not open
    # MIGRATION(expires=2027-02-01): before the config is loaded.
    machine_migration.migrate_server_config()
    server, problems = instance.read_config()
    homes = {"libraries_home": server.libraries_home, "routines_home": server.routines_home}
    ownview.prune()
    # A container's library is an empty bind mount at first boot, and the util sync installs
    # only into an existing `utils/`. Never fatal, exactly as in the web lifespan.
    try:
        ensure_library(server.libraries_home, remote=server.libraries_remote)
    except Exception as exc:
        log.warning("library bootstrap %s: %s", server.libraries_home, exc)
    seed_sync.sync_seed_utils(**homes)
    seed_sync.sync_seed_library_docs(**homes)
    # Entry by entry: the file sync above only adds files, so it cannot carry an `assists:` entry
    # into a rule the library already has. What no sync could carry is then reported.
    seed_sync.sync_seed_rule_assists(**homes)
    seed_declarations.report(**homes)
    seed_sync.adopt_library_edits(**homes)   # out-of-band edits get history
    # MIGRATION(expires=2027-02-01): after the adoption, so what it replaces is in the history.
    machine_migration.migrate_library(**homes)
    # MIGRATION(expires=2027-02-01): before the app loads any routine.
    retired_setting.migrate_retired_setting(server.routines_home)
    machine_migration.migrate_grants(server.routines_home, server.conversations_home,
                                     server.background_home)
    # MIGRATION(expires=2027-02-01): before anything reads a job.
    jobs_migration.migrate_stores(server.routines_home, server.conversations_home,
                                  server.background_home)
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
