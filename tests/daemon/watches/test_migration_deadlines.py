"""A migration marker's deadline reaches the console: filed once a day while it is near, and as
blocked work once it has passed, when every gate on the host is red about files nobody touched.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from helpers import health_events, tmp_server
from rsched.core import migration_markers
from rsched.daemon.watches import migration_deadlines


@pytest.fixture
def marked(tmp_path, monkeypatch):
    """A server whose source tree is one marker file, expiring on the date given."""
    def make(expires: str):
        marker = tmp_path / "migrate_thing.py"
        marker.write_text(f'"""A one-shot thing — MIGRATION(expires={expires}).\n"""\n\n'
                          "def run_migration(server):\n    return {}\n", encoding="utf-8")
        monkeypatch.setattr(migration_deadlines, "expired",
                            lambda today: migration_markers.expired(today, [marker]))
        monkeypatch.setattr(migration_deadlines, "due_soon",
                            lambda today: migration_markers.due_soon(today, paths=[marker]))
        return tmp_server(tmp_path)
    return make


async def test_an_expired_marker_is_filed_as_blocked_work(marked):
    server = marked("2026-01-02")
    await migration_deadlines.MarkerWatch(server).tick()
    [row] = health_events(server.routines_home)
    assert row["event"] == "migration_expired"
    assert row["markers"] == 1 and row["expires"] == "2026-01-02"
    assert "migrate_thing.py" in row["detail"], "the row says WHAT to delete"
    assert not row["routine"] and not row["run_id"], "an instance fact, not a routine's"


async def test_a_marker_near_its_date_is_filed_with_the_days_left(marked):
    soon = (datetime.now(UTC).date() + timedelta(days=3)).isoformat()
    server = marked(soon)
    await migration_deadlines.MarkerWatch(server).tick()
    [row] = health_events(server.routines_home)
    assert row["event"] == "migration_due_soon"
    assert row["soonest"] == soon and row["markers"] == 1
    assert "3 day(s)" in row["detail"] and "migrate_thing.py" in row["detail"]


async def test_the_condition_is_filed_once_a_day_not_once_a_tick(marked):
    server = marked("2026-01-02")
    watch = migration_deadlines.MarkerWatch(server)
    for _ in range(4):
        await watch.tick()
    assert len(health_events(server.routines_home)) == 1
    watch._due._taken = date(2000, 1, 1)                 # the next day comes
    await watch.tick()
    assert len(health_events(server.routines_home)) == 2


async def test_a_marker_far_off_files_nothing(marked):
    server = marked("2099-12-31")
    await migration_deadlines.MarkerWatch(server).tick()
    assert health_events(server.routines_home) == []


async def test_a_scan_that_raises_does_not_reach_the_tick(marked, monkeypatch):
    server = marked("2026-01-02")

    def boom(_today):
        raise OSError("the tree went away")
    monkeypatch.setattr(migration_deadlines, "expired", boom)
    await migration_deadlines.MarkerWatch(server).tick()
    assert health_events(server.routines_home) == []
