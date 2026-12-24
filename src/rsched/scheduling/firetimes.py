"""When a cron fires — the one place a fire instant is computed, so the console's week view
draws exactly what the scheduler fires.

A wall-clock time that happens twice fires once. A cron whose minute AND hour fields both name
fixed values (`30 2 * * *`) describes wall-clock times: when daylight saving repeats an hour it
fires at the first occurrence only, and a time inside a skipped hour fires at the jump. A cron
with a wildcard minute or hour (`*/20 2 * * *`) describes an interval and keeps firing once
per real hour.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol
from zoneinfo import ZoneInfo

from croniter import croniter

if TYPE_CHECKING:
    from collections.abc import Iterator


class Schedulable(Protocol):
    """What the fire math needs. RoutineConfig satisfies it directly; a LANE's cron/tz is
    adapted to this shape (`lanes.schedulable`), so both ride the same rules.
    """

    cron: str
    tz: str
    enabled: bool


def names_wall_times(cron: str) -> bool:
    """True when `cron` names fixed wall-clock times: neither its minute nor its hour field is
    a wildcard. The `@` shorthands all name midnight except `@hourly`, which is an interval.
    """
    fields = cron.split()
    if fields and fields[0].startswith("@"):
        return fields[0].lower() != "@hourly"
    return len(fields) >= 2 and not fields[0].startswith("*") and not fields[1].startswith("*")


def _repeats_a_wall_time(t: datetime, tz: ZoneInfo) -> bool:
    """True when `t` is the SECOND occurrence of a local time the clock passes twice.

    Decided from the instant alone: croniter's `fold` attribute is not reliable on what it
    returns, so the two readings of the wall time are rebuilt and `t` compared with the later.
    A repeated time reads EARLIER at fold=0 than at fold=1; a skipped one (spring forward) reads
    the other way round and is never a repeat.
    """
    wall = t.replace(tzinfo=None)
    first = wall.replace(tzinfo=tz, fold=0).astimezone(UTC)
    second = wall.replace(tzinfo=tz, fold=1).astimezone(UTC)
    return first < second and t.astimezone(UTC) == second


def iter_fires(cron: str, tz_name: str, after: datetime) -> Iterator[datetime]:
    """Every instant `cron` fires at in `tz_name` after `after` (exclusive), in order, the
    repeated occurrence of a fixed wall time left out. Endless: the caller bounds it.
    """
    tz = ZoneInfo(tz_name)
    it = croniter(cron, after.astimezone(tz))
    fixed = names_wall_times(cron)
    while True:
        t = it.get_next(datetime)
        if not (fixed and _repeats_a_wall_time(t, tz)):
            yield t


def next_fire(cfg: Schedulable, after: datetime) -> datetime | None:
    """The first instant `cfg` fires at after `after`; None for a schedule that is switched
    off (a PAUSED lane reads the same way) or has no cron.
    """
    if not cfg.cron or not cfg.enabled:
        return None
    return next(iter_fires(cfg.cron, cfg.tz, after))
