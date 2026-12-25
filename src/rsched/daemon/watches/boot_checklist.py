"""The post-deploy checklist, run by the daemon itself once per process shortly after it starts
serving, so a restart nobody typed `rsched postdeploy` after is verified too.

It runs the command's own `run_checks` and appends the command's own row, marked with its trigger:
automatic and typed rows stay comparable. Asking itself over loopback, it catches a process that
did not relaunch, but never a deploy to the wrong host — only `rsched postdeploy --url` can.
"""

from __future__ import annotations

import asyncio
import logging
import time

from rsched.config import ServerConfig
from rsched.core.ids import now_iso
from rsched.core.paths import append_jsonl
from rsched.daemon import postdeploy_probe
from rsched.daemon.postdeploy import (
    FAIL,
    RECORD_FILE,
    Check,
    exit_code,
    record_row,
    summary_line,
)
from rsched.health.log import log_health_event

log = logging.getLogger("rsched.daemon.postdeploy-watch")

#: How long after boot the first attempt waits: the checks read this process's own port, which
#: listens only once startup is over.
FIRST_ATTEMPT_S = 20.0

#: Between attempts, and how many. A port still silent after the last one is itself the finding.
RETRY_S = 15.0
ATTEMPTS = 6

_TRIGGER = "daemon boot"


async def after_boot(server: ServerConfig) -> None:
    """Run the checklist once, off the event loop. Started by the web app's lifespan, the moment
    this process begins to serve. Never raises; a cancelled wait leaves no row.
    """
    try:
        await asyncio.sleep(FIRST_ATTEMPT_S)
        await asyncio.to_thread(run_now, server)
    except Exception:
        log.exception("postdeploy-watch: the post-boot checklist raised")


def run_now(server: ServerConfig) -> list[Check]:
    """The blocking half: wait for our own port, run the checks, append the row, file a FAIL.
    Returns the checks.
    """
    url = f"http://127.0.0.1:{server.port}"
    checks, status = postdeploy_probe.run_checks(server, url, _TRIGGER, wait_s=0)
    for attempt in range(1, ATTEMPTS):
        if status is not None:
            break
        log.info("postdeploy-watch: %s has not answered yet (attempt %d/%d)",
                 url, attempt, ATTEMPTS)
        time.sleep(RETRY_S)
        checks, status = postdeploy_probe.run_checks(server, url, _TRIGGER, wait_s=0)
    log.info("postdeploy-watch: %s", summary_line(checks))
    path = server.routines_home / RECORD_FILE
    try:
        append_jsonl(path, {**record_row(now_iso(), url, status, checks), "trigger": _TRIGGER})
    except OSError as exc:      # the checks are the product; the record is best-effort
        log.warning("postdeploy-watch: NOT recorded (%s): %s", path, exc)
    if exit_code(checks):
        _file_failure(server, checks)
    return checks


def _file_failure(server: ServerConfig, checks: list[Check]) -> None:
    """File `postdeploy_failed`: the record is a file no console page shows."""
    failed = [c for c in checks if c.verdict == FAIL]
    detail = "; ".join(f"{c.name}: {c.detail}" for c in failed)
    log_health_event(server.routines_home, "postdeploy_failed", routine="", run_id="",
                     detail=f"the post-boot deploy checklist FAILED — {detail}",
                     checks=",".join(c.name for c in failed))
    log.warning("postdeploy-watch: FAIL — %s", detail)
