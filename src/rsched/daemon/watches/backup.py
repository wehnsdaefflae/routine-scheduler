"""The nightly snapshot's watch: judge it (`readmodels/backup_state`), file `backup_stale` at most
once a day while it is stale, and keep the verdict for the console.

The stamps sit on a network share, so only this watch reads them, in a worker thread; a request
reads the kept verdict. One that is too old, or that a failed check would have replaced, is served
as unknown — a share that stopped answering must never keep a backup looking fresh.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from time import monotonic

from rsched.config import ServerConfig
from rsched.health.log import log_health_event
from rsched.readmodels import backup_state
from rsched.readmodels.backup_state import Verdict

from .cadence import Interval

log = logging.getLogger("rsched.daemon")

#: How often the stamps are re-read. They move twice a night.
CHECK_EVERY_S = 60.0

#: How old a kept verdict may be and still be served: several missed checks.
VERDICT_MAX_AGE_S = 300.0


class BackupWatch:
    """The daemon's backup check, and the verdict the console reads."""

    def __init__(self, server: ServerConfig) -> None:
        self.server = server
        self._due = Interval(CHECK_EVERY_S)
        self._last_filed: datetime | None = None
        #: The verdict and when it was read — replaced whole, so a reader on another thread sees
        #: one check's verdict or the next one's, never half of each.
        self._kept: tuple[Verdict, float] | None = None

    def current(self) -> Verdict | None:
        """The last check's verdict, or None (UNKNOWN, never a fresh backup) when there is no
        current one. Reads memory only, so a request may call it.
        """
        kept = self._kept
        if kept is None or monotonic() - kept[1] > VERDICT_MAX_AGE_S:
            return None
        return kept[0]

    async def tick(self) -> None:
        """The scheduler's entry: a check once every CHECK_EVERY_S."""
        if self._due.take():
            await self.check()

    async def check(self) -> None:
        """Read the stamps off the event loop, keep the verdict, and file the event if it is due.
        Never raises.
        """
        try:
            verdict = await asyncio.to_thread(backup_state.staleness,
                                              routines_home=self.server.routines_home)
        except Exception:
            self._kept = None
            log.exception("backup-watch: reading the completion stamp raised")
            return
        self._kept = (verdict, monotonic())
        if verdict.state != "stale":
            self._last_filed = None     # so the next staleness is reported at once
            return
        now = datetime.now(UTC)
        if self._last_filed is not None and now - self._last_filed < timedelta(days=1):
            return
        self._last_filed = now
        log_health_event(self.server.routines_home, "backup_stale",
                         routine="", run_id="", detail=verdict.detail)
        log.warning("backup-watch: %s", verdict.detail)
