"""Containing the failures of a daemon manager's pass, and filing each failure EPISODE once.

A pass that raised into the scheduler loop would stop scheduling, and one broken item inside it
would starve every item after it on every tick. `ItemGuard` contains one item's failure;
`PassGuard` contains a failure earlier than any item — a store that will not load. Each failure is
logged on every pass, and filed as `scheduler_tick_error` only until the next success, because a
row per five-second tick would bury the stream.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from rsched.health.log import log_health_event

log = logging.getLogger("rsched.daemon")


class ItemGuard:
    """One manager's guard: `with guard.item(key): await …` contains that item's failure."""

    def __init__(self, routines_home: Path, manager: str) -> None:
        self.routines_home = routines_home
        self.manager = manager
        self._failing: set[str] = set()

    @contextmanager
    def item(self, key: str) -> Iterator[None]:
        try:
            yield
        except Exception:
            log.exception("%s: %s failed — the rest of the pass continues", self.manager, key)
            if key not in self._failing:
                self._failing.add(key)
                log_health_event(self.routines_home, "scheduler_tick_error", routine=key,
                                 run_id="", detail=f"{self.manager}: servicing {key} raised "
                                                   "on a tick; see the daemon log")
        else:
            self._failing.discard(key)


class PassGuard:
    """One manager's whole-pass guard: `with guard.tick(): …` contains a pass that dies before it
    reaches an item, so it is keyed on the manager.
    """

    def __init__(self, routines_home: Path, manager: str) -> None:
        self.routines_home = routines_home
        self.manager = manager
        self._failing = False

    @contextmanager
    def tick(self) -> Iterator[None]:
        try:
            yield
        except Exception:
            log.exception("%s: the pass failed — nothing it owed was serviced", self.manager)
            if not self._failing:
                self._failing = True
                log_health_event(self.routines_home, "scheduler_tick_error",
                                 routine="(daemon)", run_id="",
                                 detail=f"{self.manager}: a pass raised before completing, so "
                                        "whatever it owed is late; see the daemon log")
        else:
            self._failing = False
