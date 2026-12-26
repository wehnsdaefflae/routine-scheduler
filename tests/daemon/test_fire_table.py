"""What one scheduler tick starts from its fire tables, and that the loop around it survives a
pass that raises. A due entry fires once and advances; a scheduled lane fires its members in
their place; a fire nobody served yet is never recomputed away.
"""

import asyncio
from datetime import UTC, datetime

import pytest

import rsched.daemon.scheduler as sched_mod
from daemon_builders import quiet_scheduler, tick_due, until
from helpers import health_events, tmp_server
from rsched.daemon import runner_reap
from rsched.fleet import lane_runs, lanes
from rsched.runs import registry
from run_builders import FakeRunner


def _lane(server, *slugs):
    return lanes.create(server.routines_home, name="Chain", cron="0 7 * * *", tz="UTC",
                        members=[{"slug": slug} for slug in slugs])


async def test_a_due_routine_fires_and_its_entry_advances(make_routine, tmp_path):
    make_routine(slug="ticker")
    make_routine(slug="later")
    runner = FakeRunner()
    sched = quiet_scheduler(tmp_server(tmp_path, create=False), runner)
    await tick_due(sched, routines=["ticker"])
    assert runner.fired == [("ticker", "schedule")]
    assert sched.next_fires["ticker"] > datetime.now(UTC)


async def test_a_due_fire_survives_a_rescan(make_routine, tmp_path):
    """The rescan recomputes every entry from now, which for a fire that came due since the last
    tick would be the one after it."""
    make_routine(slug="owed")
    runner = FakeRunner()
    sched = quiet_scheduler(tmp_server(tmp_path, create=False), runner)
    assert sched.next_fires["owed"] > datetime.now(UTC)
    due = sched.next_fires["owed"] = datetime(2026, 1, 1, tzinfo=UTC)
    sched.rescan()
    assert sched.next_fires["owed"] == due


def test_a_scheduled_lane_takes_over_its_members_own_crons(make_routine, tmp_path):
    """One fire path per routine: a member of a lane WITH a cron has no entry of its own, a
    member of an unscheduled lane keeps its own, and losing the lane's cron gives it back."""
    make_routine(slug="chained")
    make_routine(slug="loose")
    server = tmp_server(tmp_path, create=False)
    lanes.create(server.routines_home, name="Plain", members=[{"slug": "loose"}])
    lane = _lane(server, "chained")
    sched = quiet_scheduler(server, FakeRunner())
    assert set(sched.next_fires) == {"loose"}
    assert set(sched.lane_next_fires) == {lane["id"]} == set(sched.snapshot()["lane_next_fires"])
    lanes.update(server.routines_home, lane["id"], cron="")
    sched.rescan()
    assert set(sched.next_fires) == {"loose", "chained"}
    assert sched.lane_next_fires == {}


async def test_a_due_lane_arms_its_chain_and_fires_the_first_member_only(make_routine, tmp_path):
    make_routine(slug="first")
    make_routine(slug="second")
    server = tmp_server(tmp_path, create=False)
    lane = _lane(server, "first", "second")
    runner = FakeRunner()
    sched = quiet_scheduler(server, runner)
    await tick_due(sched, lanes=[lane["id"]])
    assert runner.fired == [("first", "lane")]
    assert sched.lane_next_fires[lane["id"]] > datetime.now(UTC)
    rec = lane_runs.read(server.routines_home, lane["id"])
    assert rec["armed_by"] == "schedule" and rec["current_run"].startswith("first:")


async def test_a_lane_due_while_its_chain_is_in_flight_is_refused_on_the_record(make_routine,
                                                                                tmp_path):
    """A wedged chain starves its whole lane, so each refused fire is a health event, keyed on
    the LANE id because a lane fires no routine of its own."""
    make_routine(slug="first")
    server = tmp_server(tmp_path, create=False)
    lane = _lane(server, "first")
    runner = FakeRunner()
    sched = quiet_scheduler(server, runner)
    await tick_due(sched, lanes=[lane["id"]])
    await tick_due(sched, lanes=[lane["id"]])
    assert runner.fired == [("first", "lane")]
    [event] = health_events(server.routines_home, event="lane_fire_refused")
    assert (event["routine"], event["run_id"]) == (lane["id"], "")
    assert "still in flight" in event["detail"]


@pytest.mark.parametrize(("broken", "named"), [("rescan", "boot rescan"), ("reap", "orphan"),
                                               ("tick", "tick")])
async def test_a_pass_that_raises_does_not_stop_the_scheduler(make_routine, tmp_path, monkeypatch,
                                                              broken, named):
    """A full disk at boot is exactly when a crash leaves orphans behind. Raised out of
    `run_forever`, it would leave a console that serves while nothing ever fires again."""
    make_routine(slug="ticker")
    monkeypatch.setattr(sched_mod, "TICK_S", 0.001)
    server = tmp_server(tmp_path, create=False)
    runner = FakeRunner()
    sched = quiet_scheduler(server, runner)
    failures = []

    def full_disk(*args):
        failures.append(args)
        raise OSError(28, "No space left on device")

    if broken == "rescan":
        real_scan = registry.scan
        monkeypatch.setattr(registry, "scan", lambda *args: real_scan(*args) if failures
                            else full_disk(*args))
        sched.catalog = {}
    elif broken == "reap":
        monkeypatch.setattr(runner_reap, "recover_orphans", full_disk)
    else:
        real = sched.detached.tick

        async def fails_after_boot():
            if sched.booted.is_set() and not failures:
                full_disk()
            await real()
        monkeypatch.setattr(sched.detached, "tick", fails_after_boot)
    loop = asyncio.create_task(sched.run_forever())
    await until(lambda: failures and sched.booted.is_set())
    if broken == "rescan":
        sched.rescan()
    sched.next_fires["ticker"] = datetime(2026, 1, 1, tzinfo=UTC)
    await until(lambda: runner.fired == [("ticker", "schedule")])
    loop.cancel()
    [event] = health_events(server.routines_home, event="scheduler_tick_error")
    assert named in event["detail"]
