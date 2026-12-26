"""A missed fire is SKIPPED whatever the reason, recorded on the health stream, and never made
up: nothing the daemon keeps on disk or in memory owes a run for it later.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import yaml

import rsched.daemon.scheduler as sched_mod
from daemon_builders import quiet_scheduler, tick_due
from helpers import health_events, server_for, tmp_server
from rsched.config import RoutineConfig, load_routine
from rsched.daemon import missed_fires
from rsched.fleet import lane_runs, lanes
from rsched.health.vocab import BLOCKED_EVENTS, EVENTS
from rsched.scheduling import pause, schedule_once
from run_builders import FakeRunner


@pytest.fixture
def clock(monkeypatch):
    """The scheduler's own clock, set by the test."""
    def at(moment: datetime) -> None:
        monkeypatch.setattr(sched_mod, "_now", lambda: moment)
    return at


@pytest.fixture
def fleet(make_routine, tmp_path):
    """A server with `solo`, a weekly routine of its own, and `member`, in a lane with a weekly
    cron: the two things that can come due."""
    for slug in ("solo", "member"):
        make_routine(slug=slug)
    server = tmp_server(tmp_path, create=False)
    lane = lanes.create(server.routines_home, name="Weekly", members=[{"slug": "member"}],
                        cron="0 5 * * 6", tz="UTC")
    return server, lane["id"]


def _owes_nothing(server) -> None:
    home = server.routines_home
    assert lane_runs.in_flight(home) == []
    assert schedule_once.pending_requests(home, "solo") == []
    assert schedule_once.pending_requests(home, "member") == []
    for store in ("lane-fires.json", "routine-fires.json"):        # no watermark, no owed fire
        assert not (home / ".control" / store).exists()


async def test_three_fires_missed_while_the_daemon_was_down_start_nothing(fleet, clock):
    """The daemon goes down on a Sunday and comes back after three weekly fires of each: the
    boot records that a fire was missed, and the first run is the next one on the cron."""
    server, lane_id = fleet
    sunday = datetime(2026, 11, 1, 12, tzinfo=UTC)
    clock(sunday)
    before = quiet_scheduler(server, FakeRunner())
    await before._start_due_work()                      # the last tick persists the table
    back = sunday + timedelta(weeks=3)
    clock(back)
    runner = FakeRunner()
    sched = quiet_scheduler(server, runner)
    await sched._boot()
    await sched._start_due_work()
    assert runner.fired == [] == runner.resumed
    _owes_nothing(server)
    missed = [(e["event"], e["routine"]) for e in health_events(server.routines_home)
              if "missed" in e["event"]]
    assert sorted(missed) == [("fire_missed", "solo"), ("lane_fire_missed", lane_id)]

    assert back < sched.next_fires["solo"] <= back + timedelta(weeks=1)
    assert back < sched.lane_next_fires[lane_id] <= back + timedelta(weeks=1)
    clock(sched.next_fires["solo"])
    await sched._start_due_work()
    assert runner.fired == [("solo", "schedule")]


async def test_a_fire_due_under_a_pause_is_recorded_and_not_made_up_on_resume(fleet):
    """The record names the cadence, because that is what the skip cost: a week for these two,
    ten minutes for another routine."""
    server, lane_id = fleet
    home = server.routines_home
    pause.set_paused(server, True)
    runner = FakeRunner()
    sched = quiet_scheduler(server, runner)
    assert sched.snapshot()["paused"] is True
    await tick_due(sched, routines=["solo"], lanes=[lane_id])
    [solo] = health_events(home, event="fire_paused")
    assert (solo["routine"], solo["run_id"], solo["cron"]) == ("solo", "", "0 7 * * 1")
    assert "solo" in solo["detail"] and "not made up" in solo["detail"] and solo["next_fire"]
    [lane] = health_events(home, event="lane_fire_paused")
    assert (lane["routine"], lane["run_id"], lane["cron"]) == (lane_id, "", "0 5 * * 6")
    assert "Weekly" in lane["detail"] and "paused" in lane["detail"] and lane["next_fire"]

    pause.set_paused(server, False)
    assert sched.snapshot()["paused"] is False
    for _ in range(3):
        await sched._start_due_work()
    assert runner.fired == []
    _owes_nothing(server)
    now = datetime.now(UTC)
    assert sched.next_fires["solo"] > now and sched.lane_next_fires[lane_id] > now


def test_only_a_persisted_fire_already_due_is_reported_missed(tmp_path):
    server = server_for(tmp_path / "routines" / "r")
    now = datetime(2026, 12, 9, 10, 5, tzinfo=UTC)
    due = now - timedelta(minutes=5)
    missed_fires.PersistedFireTable(server).persist(
        {"alpha": due, "beta": now + timedelta(hours=1)}, {"grp-1": due})
    assert missed_fires.PersistedFireTable(server).report_missed(now) == 2
    rows = health_events(server.routines_home)
    assert sorted((r["event"], r["routine"]) for r in rows) == [
        ("fire_missed", "alpha"), ("lane_fire_missed", "grp-1")]
    assert all(r["due"] == due.isoformat() for r in rows)


def test_a_table_never_written_reports_nothing(tmp_path):
    server = server_for(tmp_path / "routines" / "r")
    assert missed_fires.PersistedFireTable(server).report_missed(datetime.now(UTC)) == 0


@pytest.mark.parametrize("event", ["fire_paused", "lane_fire_paused"])
def test_the_blocked_work_fold_shows_a_paused_skip(event):
    """Work that was due did not happen, so the console's blocked-work fold must carry it: an
    event known to the writer alone is read by nobody."""
    assert event in EVENTS and BLOCKED_EVENTS[event].strip()


def test_a_leftover_catchup_key_is_reported_and_read_by_nothing(make_routine):
    """An unknown `schedule:` key is a problem line, never a refusal, and this one's line says
    what replaced it instead of asking about the spelling."""
    d = make_routine(slug="leftover")
    raw = yaml.safe_load((d / "routine.yaml").read_text(encoding="utf-8"))
    raw["schedule"]["catchup"] = "run_once"
    (d / "routine.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    cfg, problems = load_routine(d)
    assert cfg is not None and cfg.cron == "0 7 * * 1"
    assert "catchup" not in RoutineConfig.model_fields
    line = next(p for p in problems if p.startswith("schedule.catchup"))
    assert "was removed" in line and "skipped" in line and "(ignored)" in line
