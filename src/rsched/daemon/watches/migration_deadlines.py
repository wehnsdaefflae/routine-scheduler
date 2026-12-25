"""The migration deadlines' watch: files `migration_due_soon` while a declared expiry is near, and
`migration_expired` once one has passed and reds the release gate.

It reads the same declarations as the policy test (`core/migration_markers`), so it can neither
claim a deadline the gate does not enforce nor miss one it does. Once a day is enough: the tree
does not change under a running process, and the windows are measured in days.
"""

from __future__ import annotations

import asyncio
import logging

from rsched.config import ServerConfig
from rsched.core.migration_markers import Declared, due_soon, expired
from rsched.health.log import log_health_event

from .cadence import Daily

log = logging.getLogger("rsched.daemon")


def overdue_detail(found: list[Declared]) -> str:
    """What expired declarations mean, naming each file to clear."""
    listed = ", ".join(f"{d.path.name} ({d.expires})" for d in found)
    return (f"{len(found)} MIGRATION marker(s) are PAST their expiry: {listed}. "
            "tests/policy/test_policy.py fails on an expired marker, so every release gate on this "
            "host is red until the converged migration code is deleted — the "
            "delete-after-convergence policy's own prescription (CLAUDE.md)")


def soon_detail(soon: list[tuple[int, Declared]]) -> str:
    """What approaching deadlines mean, with the days left on each."""
    listed = ", ".join(f"{d.path.name} in {left} day(s) ({d.expires})" for left, d in soon)
    return (f"{len(soon)} MIGRATION marker(s) expire soon: {listed}. On the day, every release "
            "gate on this host reds on these files — delete the converged migration code now, "
            "while it is still someone's choice rather than a blocked release")


class MarkerWatch:
    """The daemon's migration-deadline check: one event of each kind per day while it holds."""

    def __init__(self, server: ServerConfig) -> None:
        self.server = server
        self._due = Daily()

    async def tick(self) -> None:
        """Once a day, read the declared expiries in a thread (the scan walks every source file)
        and file what is due. Never raises.
        """
        today = self._due.take()
        if today is None:
            return
        try:
            overdue, soon = await asyncio.to_thread(lambda: (expired(today), due_soon(today)))
        except Exception:
            log.exception("marker-watch: reading the declared migration expiries raised")
            return
        if overdue:
            detail = overdue_detail(overdue)
            log_health_event(self.server.routines_home, "migration_expired",
                             routine="", run_id="", detail=detail,
                             markers=len(overdue), expires=overdue[0].expires)
            log.warning("marker-watch: %s", detail)
        if soon:
            detail = soon_detail(soon)
            log_health_event(self.server.routines_home, "migration_due_soon",
                             routine="", run_id="", detail=detail,
                             markers=len(soon), soonest=soon[0][1].expires)
            log.info("marker-watch: %s", detail)
