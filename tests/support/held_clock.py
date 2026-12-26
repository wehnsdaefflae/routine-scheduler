"""A clock the test holds: the modules under test read this moment as now, so a stamp written
relative to it stands on the same side of every window however long the test takes."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import ModuleType

#: The moment a held clock shows unless the test names another.
NOW = datetime(2026, 5, 6, 12, 0, tzinfo=UTC)


def hold_clock(monkeypatch, *modules: ModuleType, at: datetime = NOW) -> None:
    """Make `datetime.now` in each of `modules` answer `at`. Call it again to move the clock."""
    class Held(datetime):
        @classmethod
        def now(cls, tz=None):
            return at.astimezone(tz) if tz else at.astimezone().replace(tzinfo=None)

    for module in modules:
        monkeypatch.setattr(module, "datetime", Held)


def ago(hours: float = 0, *, now: datetime = NOW, **span: float) -> str:
    """The stamp `hours` (and any other `timedelta` span) before `now`; negative is ahead."""
    return (now - timedelta(hours=hours, **span)).isoformat()
