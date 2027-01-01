"""Removes the scratch folders nobody came back for (`core/scratch.py`).

An engine removes its own when its run is over. What is left belongs to a run that ended any
other way, or that died before it could, and is removed once it is older than the time a resume
is given. A live run's is never touched.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import TYPE_CHECKING

from rsched.core import scratch
from rsched.sandbox.sandbox import run_homes

from .cadence import Interval

if TYPE_CHECKING:
    from rsched.daemon.runner import Runner

log = logging.getLogger("rsched.scratch_watch")

#: How often the homes are looked through: one listing per home, and no folder is urgent.
CHECK_EVERY_S = 300.0


class ScratchWatch:
    """The daemon's look at the scratch folders of every home."""

    def __init__(self, runner: Runner) -> None:
        self.runner = runner
        self._due = Interval(CHECK_EVERY_S)

    async def tick(self) -> None:
        """The scheduler's entry: a look once every CHECK_EVERY_S, in a thread. Never raises."""
        if not self._due.take():
            return
        live = frozenset(scratch.folder(run.run_dir.parent.parent, run.run_dir.name)
                         for run in list(self.runner.active.values()))
        try:
            await asyncio.to_thread(self.check, live)
        except Exception:
            log.exception("scratch watch tick failed")

    def check(self, live: frozenset[Path]) -> list[Path]:
        """Remove every overdue scratch folder and name them. `live` is the folder of each
        running run.
        """
        removed: list[Path] = []
        for home in run_homes(self.runner.server):
            for made in scratch.overdue(home, active=live):
                scratch.discard(made)
                removed.append(made)
        if removed:
            log.info("scratch_removed count=%d: %s", len(removed),
                     ", ".join(str(p) for p in removed[:5]))
        return removed
