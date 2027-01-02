"""Names the routines and conversations that hold a large share of the disk
(`readmodels/data_held`): `data_heavy`, one row per routine per day while it holds more than its
bar, and the reading the console asks whether it still does.

Nothing is removed here. What a routine keeps is its own or the person's, and only they know what
is still needed.
"""

from __future__ import annotations

import asyncio
import logging
from time import monotonic

from rsched.config import ServerConfig
from rsched.health.log import filed_within, log_health_event
from rsched.readmodels import data_held
from rsched.sandbox.sandbox import run_homes

from .cadence import Interval

log = logging.getLogger("rsched.daemon")

#: How often every home is measured. A disk fills faster than a day, and a walk of all of them
#: costs the time of one listing of each folder.
CHECK_EVERY_S = 3600.0

#: How old a kept reading may be and still be served: a few missed checks.
READING_MAX_AGE_S = 3 * CHECK_EVERY_S

#: The hours one filed row speaks for its routine.
_LATCH_HOURS = 24


class DataWatch:
    """The daemon's look at what each routine holds, and the reading the console reads."""

    def __init__(self, server: ServerConfig) -> None:
        self.server = server
        self._due = Interval(CHECK_EVERY_S)
        #: slug -> over its bar (None: not measured), and when the homes were read. Replaced
        #: whole, so a reader on another thread sees one check's reading or the next one's.
        self._kept: tuple[dict[str, bool | None], float] | None = None

    def current(self, slug: str) -> bool | None:
        """Whether `slug` holds more than its bar by the last check; None when that is not known.
        A routine the last check did not find holds nothing. Reads memory only, so a request may
        call it.
        """
        kept = self._kept
        if kept is None or monotonic() - kept[1] > READING_MAX_AGE_S:
            return None
        return kept[0].get(slug, False)

    async def tick(self) -> None:
        """The scheduler's entry: a look once every CHECK_EVERY_S, in a thread. Never raises."""
        if not self._due.take():
            return
        try:
            await asyncio.to_thread(self.check)
        except Exception:
            self._kept = None
            log.exception("data-watch: measuring the homes raised")

    def check(self) -> dict[str, bool | None]:
        """Measure every routine of every home, keep the reading, and file what is due."""
        reading: dict[str, bool | None] = {}
        for home in run_homes(self.server):
            bar = data_held.bar(home)
            answers = bar is not None
            for routine_dir in data_held.holders(home):
                slug = routine_dir.name
                held = data_held.held(routine_dir) if answers else None
                if held is None or bar is None:
                    # A home that stopped answering is not asked again for every routine in it.
                    answers = False
                    reading[slug] = None
                    continue
                reading[slug] = held.total > bar
                if reading[slug]:
                    self._file(slug, held, bar)
        self._kept = (reading, monotonic())
        return reading

    def _file(self, slug: str, held: data_held.Held, bar: int) -> None:
        home = self.server.routines_home
        if filed_within(home, "data_heavy", slug, _LATCH_HOURS):
            return
        detail = held.said(bar)
        log_health_event(home, "data_heavy", routine=slug, run_id="", detail=detail,
                         bytes=held.total, bar=bar)
        log.warning("data-watch: %s %s", slug, detail)
