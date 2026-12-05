"""`rsched daemon` — the boot sequence systemd actually runs.

Split out of `cli.py` (F393). This is not one command among many: it is the ordered boot of a
live instance — config bootstrap, library creation and sync, then the
web app and scheduler. The ORDER is load-bearing and commented as such, which is exactly why it does
not belong inside a dispatcher that otherwise just parses argv.
"""

from __future__ import annotations

from .config import load_server_config

#: The ONE log line shape: the daemon's own log, and an engine subprocess's stderr, which the
#: daemon scans for `WARNING`/`ERROR` lines to re-emit after a clean finish
#: (`daemon/runner_state._notable_stderr`) — so the level name has to be IN the line.
LOG_FORMAT = "%(asctime)s %(name)s %(levelname)s %(message)s"


def cmd_daemon(_args) -> int:
    import logging
    import os

    import uvicorn

    from .web.app import create_app

    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT)
    from .bootstrap import (
        adopt_library_edits,
        ensure_config,
        sync_seed_library_docs,
        sync_seed_utils,
    )
    from .utils_lib import ensure_library
    ensure_config()   # fresh deploy: generate config+token so the API isn't open
    server, problems = load_server_config()
    # The library repo exists BEFORE the syncs fill it. A container has no install step and its
    # library is an empty bind mount at first boot; the util sync installs only into an
    # existing utils/, and the repo used to be created by the web lifespan after these ran — so
    # a new deploy started without a single util until its second boot. Idempotent, and
    # never fatal, exactly as in the lifespan.
    try:
        ensure_library(server.libraries_home, remote=server.libraries_remote)
    except Exception as exc:
        logging.getLogger("rsched").warning("library bootstrap %s: %s",
                                            server.libraries_home, exc)
    # utils added to util-seed since bootstrap, then workflows/rules/permissions added since too,
    # then out-of-band writes (user/conversation) get history
    sync_seed_utils(server.libraries_home, routines_home=server.routines_home)
    sync_seed_library_docs(server.libraries_home, routines_home=server.routines_home)
    # The seed rules' `assists:` DECLARATIONS, per entry: the add-only file sync above cannot
    # carry a block into a rule the live library already has (rsched/seed_assists.py).
    from .seed_assists import sync_seed_rule_assists

    sync_seed_rule_assists(server.libraries_home, routines_home=server.routines_home)
    # Then SAY which live docs' engine-read declarations the add-only syncs above could not
    # carry (rsched/seed_declarations.py) — read-only, and the one number nobody had.
    from .seed_declarations import report as report_seed_declarations

    report_seed_declarations(server.libraries_home, routines_home=server.routines_home)
    adopt_library_edits(server.libraries_home, routines_home=server.routines_home)
    # MIGRATION(expires=2026-12-31): D241's last rename — the two child-run transcript events
    # become `child_start` / `child_end`. Unlike the other D241 migrations this one DOES rewrite
    # stored transcripts, because an event `type` is the token three readers dispatch on and all
    # three fail silently on an unknown one (the console drops the row, the sub-run tree renders
    # empty, a resume's inherited child set is understated). Here, before the app starts, is the
    # one moment no engine is appending to a transcript.
    from .migrate_child_events import run_migration as rename_child_events
    rename_child_events(server)
    # MIGRATION(expires=2026-12-31): the same rename's increment 2, on the documents its own
    # migration could not reach — the INSTALLED settings patterns. The add-only seed sync never
    # carries content drift into a doc the live library already holds, so all 12 patterns kept
    # the retired budget keys; `patterns/apply` copies them verbatim into every new routine and
    # the loader then DROPS them, so a deliberate ceiling silently becomes the default.
    from .migrate_pattern_budgets import run_migration as rename_pattern_budgets
    rename_pattern_budgets(server)
    for pr in problems:
        logging.getLogger("rsched").warning("config: %s", pr)
    app = create_app(server)
    # env overrides so a container can bind the LAN (RSCHED_BIND=0.0.0.0) and remap the port
    # without editing the mounted config; unset → the config's bind/port as before.
    host = os.environ.get("RSCHED_BIND") or server.bind
    port = int(os.environ.get("RSCHED_PORT") or server.port)
    # Bound graceful shutdown: the web UI holds long-lived WebSocket streams that never close on
    # their own, so an unbounded graceful shutdown hangs (a manual `systemctl restart` waited
    # the full TimeoutStopSec; the self-update restart, which SIGTERMs itself, would hang with
    # no systemd timeout at all). 10s force-closes idle streams while letting real requests finish.
    uvicorn.run(app, host=host, port=port, log_level="warning",
                timeout_graceful_shutdown=10)
    return 0
