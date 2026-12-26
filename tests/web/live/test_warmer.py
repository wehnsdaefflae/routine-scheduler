"""The read-model warmer on the event bus: a run or question event recomputes what every open tab reads,
on a thread and once per burst, Decisions before the fleet-wide fold.
"""

from __future__ import annotations

import asyncio
import contextlib
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Self

import pytest

from rsched.daemon.events import EventBus
from rsched.measures.changes import effects
from rsched.readmodels import warmer
from rsched.readmodels.decisions import catalog

PASS = ["decisions", "effects"]


class Listener:
    """The listener over a bus of its own, with both computes stood in for. `steps` is what it
    computed, in order; every step must have left the event loop's thread."""

    def __init__(self, monkeypatch, *, ready: asyncio.Event | None = None) -> None:
        self.bus = EventBus()
        self.loop = asyncio.get_running_loop()
        self.stepped = asyncio.Event()
        self.steps: list[str] = []
        self.on_loop: list[str] = []
        self.ready = ready
        self.unready: list[str] = []
        self.raises = False
        monkeypatch.setattr(effects, "changes", lambda _home: self._step("effects") or {})
        monkeypatch.setattr(catalog, "open_decisions", lambda _s: self._step("decisions") or [])

    def _step(self, name: str) -> None:
        if threading.current_thread() is threading.main_thread():
            self.on_loop.append(name)
        if self.ready is not None and not self.ready.is_set():
            self.unready.append(name)
        self.steps.append(name)
        self.loop.call_soon_threadsafe(self.stepped.set)
        if self.raises:
            raise OSError("the usage stream went away")

    async def __aenter__(self) -> Self:
        self.task = asyncio.create_task(warmer.bus_listener(
            SimpleNamespace(routines_home=Path("/nonexistent")), self.bus, self.ready))
        return self

    async def __aexit__(self, *_exc) -> None:
        self.task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self.task
        assert self.on_loop == []

    async def reach(self, count: int) -> None:
        """Wait until `count` steps were computed; the pass they belong to took every event."""
        async with asyncio.timeout(20):
            while len(self.steps) < count:
                self.stepped.clear()
                if len(self.steps) < count:
                    await self.stepped.wait()
        assert not any(q.qsize() for q in self.bus._subscribers)


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    """Bursts end after an instant, and the fold follows the boot pass at once."""
    monkeypatch.setattr(warmer, "_QUIET_S", 0.05)
    monkeypatch.setattr(warmer, "BOOT_SETTLE_S", 0.0)


async def test_the_boot_pass_waits_for_the_scheduler(monkeypatch):
    """Run at once it would compete with the boot scans and every reconnecting tab. The catalog the
    tabs wait on comes first, the fold after the burst."""
    settle_s = 0.2
    monkeypatch.setattr(warmer, "BOOT_SETTLE_S", settle_s)
    loop = asyncio.get_running_loop()
    async with Listener(monkeypatch, ready=asyncio.Event()) as warm:
        await asyncio.sleep(0.02)
        warm.ready.set()
        await warm.reach(1)
        warmed = loop.time()
        await warm.reach(2)
        assert warm.steps == PASS and warm.unready == []
        assert loop.time() - warmed > settle_s / 2


async def test_a_boot_that_never_finishes_does_not_hold_the_warmer_forever(monkeypatch):
    monkeypatch.setattr(warmer, "BOOT_WAIT_MAX_S", 0.02)
    async with Listener(monkeypatch, ready=asyncio.Event()) as warm:
        await warm.reach(2)
        assert warm.steps == warm.unready == PASS


async def test_a_burst_is_one_pass(monkeypatch):
    async with Listener(monkeypatch) as warm:
        await warm.reach(2)
        for i in range(20):
            warm.bus.publish({"event": "run_finished", "routine": "r", "run_id": f"r:{i}"})
        await warm.reach(4)
        assert warm.steps == PASS * 2
        warm.bus.publish({"event": "question_answered"})
        await warm.reach(6)
        assert warm.steps == PASS * 3


async def test_events_inside_the_settle_window_warm_decisions_only(monkeypatch):
    monkeypatch.setattr(warmer, "BOOT_SETTLE_S", 3600.0)
    async with Listener(monkeypatch) as warm:
        for count in (1, 2, 3):
            await warm.reach(count)
            assert warm.steps == ["decisions"] * count
            warm.bus.publish({"event": "run_finished"})


async def test_model_calls_wake_nothing_and_a_raise_ends_nothing(monkeypatch):
    """Every model call of every live run publishes several times a second."""
    monkeypatch.setattr(warmer, "_MAX_COALESCE_S", 0.0)         # an event that wakes is a pass
    async with Listener(monkeypatch) as warm:
        warm.raises = True
        await warm.reach(2)
        for event in ("llm_task", "llm_process", "run_finished"):
            warm.bus.publish({"event": event})
        await warm.reach(4)
        assert warm.steps == PASS * 2 and not warm.task.done()
