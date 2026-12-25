"""The `boot_reaped` health event: one row per boot that closed out runs.

It makes a recreate that RESUMED its runs countable: such a boot leaves no other trace, and a
count of only the recreates that left wreckage is biased exactly where the engine coped.
"""

from __future__ import annotations

import logging
from pathlib import Path

from rsched.health.log import log_health_event

from . import orphan_cause

log = logging.getLogger("rsched.daemon.reap.boot_event")


def log_boot_reap(routines_home: Path, orphans: int, resumed: int,
                  why: str = orphan_cause.UNRECORDED) -> None:
    """File how many runs this boot closed out, how many of them it re-opened, and `why` they
    died — the caller's to pass, because the reap has consumed the shutdown mark by now.

    A boot that reaped nothing files nothing: nearly every boot is one, and a row for each would
    let the repeat cooldown hide the others. Never raises — a diagnostic may not be why a daemon
    fails to start.
    """
    if orphans <= 0 and resumed <= 0:
        return
    try:
        started = orphan_cause.pid1_started()
        stamp = started.isoformat(timespec="seconds") if started else ""
        log_health_event(
            routines_home, "boot_reaped", routine="(daemon)", run_id="",
            detail=(f"this boot closed out {orphans} run(s) whose pid was gone and re-opened "
                    f"{resumed} of them; {why}; pid 1 (this process tree's init) started at "
                    f"{stamp or 'unknown'}"),
            orphans=orphans, resumed=resumed, pid1_started=stamp)
    except Exception:
        log.warning("boot reap event could not be filed", exc_info=True)
