"""F960: a fire that came due while the daemon was DOWN is recorded at the next boot — one
`fire_missed` / `lane_fire_missed` event per persisted fire already due — and never made up;
a fire still ahead, or a table never written, records nothing."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from helpers import server_for
from rsched.core.paths import read_jsonl
from rsched.daemon import missed_fires
from rsched.health.stream import HEALTH_EVENTS_FILE
from rsched.health.vocab import EVENTS


def test_a_fire_due_during_downtime_is_recorded_and_one_ahead_is_not(tmp_path):
    server = server_for(tmp_path / "routines" / "r")
    now = datetime(2026, 12, 9, 10, 5, tzinfo=UTC)
    missed_fires.PersistedFireTable(server).persist(
        {"alpha": now - timedelta(minutes=5), "beta": now + timedelta(hours=1)},
        {"grp-1": now - timedelta(minutes=5)})
    assert missed_fires.PersistedFireTable(server).report_missed(now) == 2
    rows = read_jsonl(server.routines_home / ".control" / HEALTH_EVENTS_FILE)
    assert sorted((r["event"], r["routine"]) for r in rows) == [
        ("fire_missed", "alpha"), ("lane_fire_missed", "grp-1")]
    assert all(r["due"] == (now - timedelta(minutes=5)).isoformat() for r in rows)
    assert {"fire_missed", "lane_fire_missed"} <= set(EVENTS)


def test_no_table_means_nothing_to_report(tmp_path):
    server = server_for(tmp_path / "routines" / "r")
    assert missed_fires.PersistedFireTable(server).report_missed(datetime.now(UTC)) == 0
