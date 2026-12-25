"""How often a watch looks: at once in a new process, then once per interval or per UTC day."""

from __future__ import annotations

from datetime import UTC, date, datetime

from rsched.daemon.watches import cadence


def test_an_interval_is_due_at_once_and_again_only_when_it_has_passed(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(cadence, "monotonic", lambda: clock[0])
    due = cadence.Interval(60.0)
    assert due.take()
    clock[0] += 59
    assert not due.take()
    clock[0] += 1
    assert due.take()


def test_restarting_an_interval_starts_the_wait_over(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(cadence, "monotonic", lambda: clock[0])
    due = cadence.Interval(60.0)
    due.restart()
    assert not due.take()
    clock[0] += 60
    assert due.take()


def test_a_daily_turn_is_taken_once_per_day(monkeypatch):
    now = [datetime(2030, 1, 1, 23, 59, tzinfo=UTC)]

    class _Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now[0].astimezone(tz)

    monkeypatch.setattr(cadence, "datetime", _Clock)
    due = cadence.Daily()
    assert due.take() == date(2030, 1, 1)
    assert due.take() is None
    now[0] = datetime(2030, 1, 2, 0, 0, tzinfo=UTC)
    assert due.take() == date(2030, 1, 2)
