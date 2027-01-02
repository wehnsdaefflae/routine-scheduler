"""Does the condition behind a blocked-work row still hold NOW?

`operator_blocks` marks the rows; this answers for each one's condition, by asking the reader
that already decides it. `None` is "cannot be told", and such a row keeps counting: only a KNOWN
`False` retires a row, never a guess.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime
from functools import cache
from typing import Any

from rsched.core import migration_markers
from rsched.fleet import lanes
from rsched.measures import overhead_reading
from rsched.readmodels import owed_work
from rsched.readmodels.backup_state import Verdict
from rsched.runs import registry
from rsched.scheduling import answer_pickup, pause


@cache
def _markers(today: date) -> tuple[bool, bool]:
    """(any declared migration marker due soon, any expired). Kept for the day: it reads every
    source file, and the tree does not change under a running process.
    """
    return bool(migration_markers.due_soon(today)), bool(migration_markers.expired(today))


def checker(state: Any) -> Callable[[str, str], bool | None]:
    """`(event, subject) -> holds now?` over the web app's live state, for one read: the
    obligations are walked at most once per checker.
    """
    server = state.server
    home = server.routines_home
    sched, runner = getattr(state, "scheduler", None), getattr(state, "runner", None)
    # the watches that keep a reading a request may not take itself
    upkeep = getattr(sched, "upkeep", None)
    today = datetime.now(UTC).date()

    @cache
    def overdue() -> dict[str, list[dict]]:
        return owed_work.overdue(home, today) if home.is_dir() else {}

    def paused(_subject: str) -> bool:
        return pause.paused(server)

    def backup_stale(_subject: str) -> bool | None:
        # The watch's kept verdict: the stamps sit on a network share no request may wait for.
        watch = getattr(upkeep, "backup", None)
        verdict: Verdict | None = watch.current() if watch is not None else None
        return {"stale": True, "ok": False}.get(verdict.state) if verdict else None

    def data_heavy(slug: str) -> bool | None:
        # The watch's kept reading: measuring a routine's folders is a walk no request may wait for.
        watch = getattr(upkeep, "data", None)
        return watch.current(slug) if watch is not None else None

    def undelivered(slug: str) -> bool | None:
        if sched is None or runner is None:
            return None
        lane_of = lanes.scheduled_lane_by_member(home)
        verdicts = [answer_pickup.pickup_of(
            server, w["home"], slug, next_fires=sched.next_fires,
            lane_next_fires=sched.lane_next_fires, is_active=runner.is_active, lane_of=lane_of)
            for w in answer_pickup.waiting_answers(server) if w["slug"] == slug]
        if any(v and v["state"] == "never" for v in verdicts):
            return True
        return None if any(v is None for v in verdicts) else False

    def missing_member(slug: str) -> bool:
        named = any(slug in lanes.member_slugs(lane) for lane in lanes.list_lanes(home))
        return named and registry.info(server, home, slug) is None

    def over_the_overhead_bar(slug: str) -> bool:
        # A revised recipe with no measured run has no reading: the recipe the row judged is gone.
        reading = overhead_reading.reading(home, slug) if slug else None
        return bool(reading and reading["over"])

    asks: dict[str, Callable[[str], bool | None]] = {
        "fire_paused": paused,
        "lane_fire_paused": paused,
        "backup_stale": backup_stale,
        "answer_undelivered": undelivered,
        "data_heavy": data_heavy,
        "lane_chain_member_skipped": missing_member,
        "obligation_overdue": lambda slug: bool(overdue().get(slug)),
        "process_overhead_high": over_the_overhead_bar,
        "migration_due_soon": lambda _subject: _markers(today)[0],
        "migration_expired": lambda _subject: _markers(today)[1],
    }

    def holds(event: str, subject: str) -> bool | None:
        ask = asks.get(event)
        return ask(subject) if ask is not None else None

    return holds
