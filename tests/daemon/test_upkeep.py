"""Upkeep runs beside the tick: a pass that hangs holds no fire and is never stacked."""

import asyncio
import threading

import pytest

from daemon_builders import quiet_scheduler, tick_due, until
from helpers import tmp_server
from rsched.daemon.events import EventBus
from rsched.daemon.scheduler import Scheduler
from rsched.endpoints.catalog import limits
from rsched.sandbox.machine import settings as machine_settings
from run_builders import FakeRunner


@pytest.mark.parametrize("manager", ["oauth", "library", "backup", "markers", "owed",
                                     "item_records", "stuck"])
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
           "item_records": "item-record-watch", "stuck": "stuck-watch"}[manager]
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


async def test_every_pass_keeps_the_machines_settings_as_the_instance_has_them(tmp_path,
                                                                               monkeypatch):
    """The broker grants nothing without them, and an edit of config.yaml reaches it no other way."""
    control = tmp_path / "control"
    control.mkdir()
    monkeypatch.setenv("MACHINE_CONTROL", str(control))
    server = tmp_server(tmp_path, create=False)
    sched = Scheduler(server, FakeRunner(), EventBus())
    written = control / machine_settings.SETTINGS_FILE

    await sched.upkeep.publish_machine_settings()
    assert written.is_file()
    server.machine_max_screens = 7
    await sched.upkeep.publish_machine_settings()
    assert '"max_screens": 7' in written.read_text(encoding="utf-8")
