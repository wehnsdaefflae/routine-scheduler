"""The util-stats snapshot is computed ONCE in the daemon, not by every engine at run end
(D-read-models (a)).
"""

from __future__ import annotations

import asyncio
import contextlib
import threading
from pathlib import Path

from fastapi.testclient import TestClient

from rsched.daemon.events import EventBus
from rsched.daemon.watches import util_stats_snapshot
from rsched.web.app import create_app
from servers import make_test_server


def _patch_windows(monkeypatch, quiet: float = 0.02, cap: float = 0.3) -> None:
    monkeypatch.setattr(util_stats_snapshot, "_QUIET_S", quiet, raising=True)
    monkeypatch.setattr(util_stats_snapshot, "_MAX_COALESCE_S", cap, raising=True)


def _count_computes(monkeypatch, calls: list, *, boom: bool = False) -> None:
    """Stand in for the real snapshot write — the point here is WHEN it is called."""
    from rsched.readmodels.stats import util_calls

    def fake(server) -> dict:
        calls.append(threading.get_ident())
        if boom:
            raise OSError("the state dir went away")
        return {"utils": []}

    monkeypatch.setattr(util_calls, "write_util_stats_snapshot", fake)


async def _listen(bus: EventBus, server=None) -> asyncio.Task:
    task = asyncio.create_task(util_stats_snapshot.bus_listener(server or object(), bus))
    await asyncio.sleep(0)          # let it reach `bus.subscribe()`
    return task


async def _stop(task: asyncio.Task) -> None:
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


def test_the_engine_no_longer_computes_the_snapshot_at_run_end():
    """The move must REMOVE the per-run cost, not add a second writer beside it: every engine
    paying for a read model no engine reads is the whole finding.
    """
    from rsched.engine.loop import runend, runtime

    for module in (runtime, runend):
        source = Path(module.__file__).read_text(encoding="utf-8")
        assert "write_util_stats_snapshot" not in source, (
            f"{module.__name__} still computes the util-stats snapshot at run end")


async def test_a_burst_of_run_events_is_one_recompute(monkeypatch):
    """Twenty runs finishing in a window must cost ONE walk of the library git log, the usage
    stream and the transcripts — not twenty."""
    _patch_windows(monkeypatch)
    calls: list = []
    _count_computes(monkeypatch, calls)
    bus = EventBus()
    task = await _listen(bus)
    try:
        for i in range(20):
            bus.publish({"event": "run_finished", "routine": "r", "run_id": f"r:{i}"})
        await asyncio.sleep(0.25)
        assert calls == calls[:1] and len(calls) == 1, calls
    finally:
        await _stop(task)


async def test_an_event_that_is_not_a_run_event_wakes_nothing(monkeypatch):
    """Every LLM call of every live run is a bus event (`llm_task`/`llm_process`). Recomputing
    on those would be far WORSE than the per-run write this replaces."""
    _patch_windows(monkeypatch)
    calls: list = []
    _count_computes(monkeypatch, calls)
    bus = EventBus()
    task = await _listen(bus)
    try:
        for event in ("llm_task", "llm_process", "question_asked", "question_answered"):
            bus.publish({"event": event})
        await asyncio.sleep(0.25)
        assert calls == []
    finally:
        await _stop(task)


async def test_the_compute_runs_off_the_event_loop(monkeypatch):
    """It is a git subprocess plus every un-counted transcript — seconds, not milliseconds. On
    the loop it would hold every fire, every stream and every request behind it."""
    _patch_windows(monkeypatch)
    calls: list = []
    _count_computes(monkeypatch, calls)
    bus = EventBus()
    task = await _listen(bus)
    try:
        bus.publish({"event": "run_finished"})
        await asyncio.sleep(0.25)
        assert len(calls) == 1
        assert calls[0] != threading.get_ident(), "the snapshot was computed ON the loop"
    finally:
        await _stop(task)


async def test_a_raising_compute_never_kills_the_listener(monkeypatch):
    """The daemon is long-lived: a telemetry write that raises must not end the subscriber and
    leave the snapshot frozen for the process's life, silently."""
    _patch_windows(monkeypatch)
    calls: list = []
    _count_computes(monkeypatch, calls, boom=True)
    bus = EventBus()
    task = await _listen(bus)
    try:
        bus.publish({"event": "run_finished"})
        await asyncio.sleep(0.25)
        assert len(calls) == 1 and not task.done()
        bus.publish({"event": "run_finished"})     # …and it is still listening
        await asyncio.sleep(0.25)
        assert len(calls) == 2 and not task.done()
    finally:
        await _stop(task)


def test_the_watch_is_mounted_in_the_daemons_lifespan(tmp_path, monkeypatch, caplog):
    """A listener nothing starts is prose. It is started where every other long-lived daemon
    task is (`web/lifespan.py`), stopped on the way out, and a death is logged when it happens.
    """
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
