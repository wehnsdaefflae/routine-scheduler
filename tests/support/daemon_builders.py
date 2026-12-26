"""Drivers for the daemon's own loop and its run supervision: one tick with chosen fires due, a
bash stand-in for the engine process, and waits that end on the event rather than on a delay.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta

from rsched.config import ServerConfig
from rsched.daemon import engine_process
from rsched.daemon.events import EventBus
from rsched.daemon.scheduler import Scheduler

#: The end of a stub engine that finished cleanly: the status its run directory then holds.
FINISHES = ("printf '{\"state\": \"finished\", \"outcome\": \"ok\", \"pid\": 1}' "
            "> runs/{TS}/status.json.tmp "
            "&& mv runs/{TS}/status.json.tmp runs/{TS}/status.json")

#: A stub engine that works until the test touches `release` in the routine's directory.
HOLDS = "until [ -e release ]; do sleep 0.01; done"


def quiet_scheduler(server: ServerConfig, runner: object) -> Scheduler:
    """A Scheduler whose fire tables are derived from disk and whose upkeep passes, which no
    fire depends on, never start."""
    sched = Scheduler(server, runner, EventBus())
    sched.upkeep.start = lambda: None
    sched.rescan()
    return sched


async def tick_due(sched: Scheduler, *, routines: Iterable[str] = (),
                   lanes: Iterable[str] = ()) -> None:
    """One tick with these routines and lanes just come due."""
    due = datetime.now(UTC) - timedelta(seconds=1)
    sched.next_fires.update(dict.fromkeys(routines, due))
    sched.lane_next_fires.update(dict.fromkeys(lanes, due))
    await sched._start_due_work()


def stub_engine(monkeypatch, script: str) -> None:
    """Run `script` in bash where the engine process would run: the working directory is the
    routine's, and `{TS}` becomes the run's timestamp. An abort then looks for its end often,
    so aborting costs no fixed wait."""
    def cmd(server, target, run_ts, *, resume=False):
        return ["bash", "-c", script.replace("{TS}", run_ts)]

    monkeypatch.setattr(engine_process, "engine_cmd", cmd)
    monkeypatch.setattr(engine_process, "KILL_POLL_S", 0.01)


async def until(cond: Callable[[], object], wait_s: float = 20.0) -> None:
    """Return once `cond` holds; fail when it has not after `wait_s`."""
    async with asyncio.timeout(wait_s):
        while not cond():  # noqa: ASYNC110 — what is waited for is a process or a file, no Event
            await asyncio.sleep(0.005)


async def settled(runner: object, wait_s: float = 30.0) -> None:
    """Return once the runner supervises nothing: every run reaped, and every leg a reap opened
    by itself run to its own end."""
    async with asyncio.timeout(wait_s):
        while runner._supervisors:
            await asyncio.gather(*runner._supervisors)
            await asyncio.sleep(0)
