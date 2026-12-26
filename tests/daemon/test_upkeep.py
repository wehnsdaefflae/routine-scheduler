"""Upkeep runs beside the tick: a pass that hangs holds no fire and is never stacked."""

import asyncio
import threading

import pytest

from daemon_builders import quiet_scheduler, tick_due, until
from helpers import tmp_server
from rsched.daemon.events import EventBus
from rsched.daemon.scheduler import Scheduler
from rsched.endpoints.catalog import limits
from run_builders import FakeRunner


@pytest.mark.parametrize("manager", ["oauth", "library", "backup", "markers", "owed",
                                     "item_records"])
async def test_a_hanging_pass_does_not_hold_the_next_fire(make_routine, tmp_path, monkeypatch,
                                                          manager):
    """Awaited inside the tick, a provider that is down would hold every cron fire, lane step and
    one-shot behind its timeout, tick after tick."""
    make_routine(slug="ticker")
    runner = FakeRunner()
    sched = quiet_scheduler(tmp_server(tmp_path, create=False), runner)
    release, calls = asyncio.Event(), []

    async def hanging():
        calls.append(1)
        await release.wait()

    pass_ = getattr(sched.upkeep, manager)
    monkeypatch.setattr(pass_, "tick", hanging)
    key = {"oauth": "oauth", "library": "library-watch", "backup": "backup-watch",
           "markers": "marker-watch", "owed": "owed-watch",
           "item_records": "item-record-watch"}[manager]
    real_off_tick = sched.upkeep._off_tick
    monkeypatch.setattr(sched.upkeep, "_off_tick",
                        lambda k, work: real_off_tick(k, work) if k == key else None)
    del sched.upkeep.start                       # the real one, reduced to the pass under test
    async with asyncio.timeout(10):
        await tick_due(sched)
        await until(lambda: calls)
        await tick_due(sched, routines=["ticker"])
        await asyncio.sleep(0)
    assert runner.fired == [("ticker", "schedule")]
    assert len(calls) == 1
    release.set()


async def test_a_slow_limits_refresh_is_never_stacked_by_later_ticks(tmp_path, monkeypatch):
    """The cache stays stale until a refresh writes it, so every tick meanwhile finds one due."""
    release, calls = threading.Event(), []

    def slow_refresh(server, *, force=False):
        calls.append(1)
        release.wait(10)
        return {"written": 0, "skipped": 0, "misses": []}

    monkeypatch.setattr(limits, "stale", lambda server: True)
    monkeypatch.setattr(limits, "refresh", slow_refresh)
    upkeep = Scheduler(tmp_server(tmp_path), FakeRunner(), EventBus()).upkeep
    upkeep.refresh_limits()
    await until(lambda: calls)
    first = upkeep._tasks["model-limits"]
    for _ in range(3):
        upkeep.refresh_limits()
        assert upkeep._tasks["model-limits"] is first
    release.set()
    await first
    upkeep.refresh_limits()
    await upkeep._tasks["model-limits"]
    assert len(calls) == 2
