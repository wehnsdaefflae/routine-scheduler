"""Per-item isolation for the daemon managers' ticks.

The trigger, one-shot and lane-run managers each serviced every item of a pass inside ONE
try/except, so a single item that raised on every pass — an unreadable spool entry, a
hand-edited lane record, a routine whose config no longer parses — ended the pass before the
items after it were reached, every five seconds, for as long as it stayed broken: one bad
routine silenced every routine that sorted after it. The detached manager had already learned
this (a per-task failure is logged and skipped); this is the same rule for the other three. The
OAuth refresh manager holds it too, for a different reason: its per-connection loop already had a
bare `except Exception` protecting the rest of the pass, but it filed NOTHING, so a connection
whose refresh failed every pass was a log line nobody reads.

A failing item is logged on every pass (the daemon log is where the traceback lives) but
filed in the health stream ONCE until it next succeeds — as `scheduler_tick_error`, the event
that already means "a scheduler pass raised, whatever it owed is late", with the item named —
because a five-second tick would otherwise write seventeen thousand rows a day about one file.

A failure EARLIER than any item — a store that will not load, a provider lookup that throws, a
record the loader cannot parse — has no item key to be filed under, so `ItemGuard` cannot see it:
each manager wrapped its whole tick in `except Exception: log.exception(...)` and put nothing on
any surface, so a pass dying before its first item was a log line nobody reads, repeating every
tick for as long as the cause stood. `PassGuard` is the same rule one level up, keyed on the
MANAGER instead of the item: one row, filed once and cleared by the next pass that COMPLETES,
under the same `scheduler_tick_error` with `routine="(daemon)"` — the spelling the vocabulary
already gives a whole pass that raised.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from rsched.health.health_events import log_health_event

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
    """One manager's whole-pass guard: `with guard.tick(): …` replaces that manager's own
    `except Exception: log.exception(…)`, so a pass that dies before any item reaches a surface.

    Keyed on the MANAGER, not on an item, because the failures it covers happen before there is
    an item to name. Filed ONCE per failure episode and cleared by the next pass that COMPLETES,
    so a cause that stands for an hour is one row and its recurrence after a good pass is a new
    one. Never re-raises: a tick that raised into the scheduler loop would stop scheduling.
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
