"""The util-stats snapshot is rewritten by the daemon alone, once per burst of run events and off
the event loop, and one pass that fails does not end the listener.
"""

from __future__ import annotations

import asyncio
import contextlib
import threading

import pytest
from fastapi.testclient import TestClient

from daemon_builders import until
from rsched.daemon.events import EventBus
from rsched.daemon.watches import util_stats_snapshot
from rsched.readmodels.stats import util_calls
from rsched.web.app import create_app
from servers import make_test_server


@pytest.fixture
async def listening(monkeypatch):
    """A running listener whose burst ends at the first silence: its bus, the threads its passes
    ran on, and `fail`, which makes them raise."""
    monkeypatch.setattr(util_stats_snapshot, "_QUIET_S", 0.02)

    class Listening:
        bus, passes, fail, task = EventBus(), [], False, None
    it = Listening()
    it.passes = []

    def write(_server) -> None:
        it.passes.append(threading.get_ident())
        if it.fail:
            raise OSError("the state dir went away")
    monkeypatch.setattr(util_calls, "write_util_stats_snapshot", write)
    it.task = asyncio.create_task(util_stats_snapshot.bus_listener(object(), it.bus))
    await asyncio.sleep(0)                               # let it reach `bus.subscribe()`
    yield it
    it.task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await it.task


async def test_a_burst_of_run_events_is_one_pass_off_the_loop(listening):
    """A pass walks the library's git log and every new transcript: seconds, which twenty runs
    ending together must cost once, and never on the thread that fires and serves."""
    for i in range(20):
        listening.bus.publish({"event": "run_finished", "run_id": f"r:{i}"})
    await until(lambda: listening.passes)
    listening.bus.publish({"event": "run_finished"})     # a second burst: the first is over
    await until(lambda: len(listening.passes) == 2)
    assert threading.get_ident() not in listening.passes


async def test_an_event_that_is_not_a_runs_wakes_nothing(listening):
    """Every model call of every live run is on the bus too."""
    for event in ("llm_task", "llm_process", "question_asked", "question_answered"):
        listening.bus.publish({"event": event})
    await asyncio.sleep(0.06)                            # three times the silence that ends a burst
    assert listening.passes == []


async def test_a_busy_fleet_cannot_put_the_pass_off_for_ever(listening, monkeypatch):
    monkeypatch.setattr(util_stats_snapshot, "_QUIET_S", 30)
    monkeypatch.setattr(util_stats_snapshot, "_MAX_COALESCE_S", 0.05)

    def chatter() -> bool:
        listening.bus.publish({"event": "run_started"})
        return bool(listening.passes)
    await until(chatter)


async def test_a_pass_that_raises_does_not_end_the_listener(listening):
    listening.fail = True
    for n in (1, 2):
        listening.bus.publish({"event": "run_finished"})
        await until(lambda n=n: len(listening.passes) == n)
    assert not listening.task.done()


def test_the_watch_is_mounted_in_the_daemons_lifespan(tmp_path, monkeypatch, caplog):
    """Stopped with the app, and a death is logged when it happens."""
    seen: list[str] = []

    async def listener(_server, _bus):
        seen.append("started")
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            seen.append("cancelled")
            raise

    async def dies(_server, _bus):
        raise RuntimeError("the watch died")

    def serve() -> None:
        with TestClient(create_app(make_test_server(tmp_path), with_scheduler=False)) as client:
            client.get("/")

    monkeypatch.setattr(util_stats_snapshot, "bus_listener", listener)
    serve()
    assert seen == ["started", "cancelled"]
    monkeypatch.setattr(util_stats_snapshot, "bus_listener", dies)
    serve()
    assert "background task 'util-stats snapshot watch' died: the watch died" in caplog.text
