"""What a tick does with work already queued while the global pause stands: a spooled webhook event
and the next member of a lane's chain wait where they are, and the first tick after the pause takes
both up. A person's own click is not the scheduler's, and runs.
"""

from __future__ import annotations

import pytest
import yaml

from daemon_builders import FINISHES, quiet_scheduler, settled, stub_engine
from helpers import tmp_server
from lane_builders import lane_routine, m
from rsched.config import load_routine
from rsched.daemon.events import EventBus
from rsched.daemon.runner import Runner
from rsched.fleet import lane_runs, lanes
from rsched.scheduling import pause, triggers
from run_builders import FakeRunner


@pytest.fixture
def paused(tmp_path):
    server = tmp_server(tmp_path)
    pause.set_paused(server, True)
    return server


async def _held_then_started(server, reason: str) -> None:
    """A routine `waiting` has its work queued: ticks start nothing until the pause lifts."""
    runner = FakeRunner()
    sched = quiet_scheduler(server, runner)
    for _ in range(3):
        await sched._start_due_work()
    assert runner.fired == [] == runner.resumed
    pause.set_paused(server, False)
    await sched._start_due_work()
    assert runner.fired == [("waiting", reason)]


async def test_a_spooled_trigger_event_waits_for_the_pause_to_lift(paused):
    config = lane_routine(paused, "waiting") / "routine.yaml"
    config.write_text(yaml.safe_dump(yaml.safe_load(config.read_text()) | {
        "triggers": [{"id": "t-1", "type": "webhook", "token": "x" * 32, "cooldown_s": 0}]}))
    triggers.write_event(paused.routines_home, "waiting", trigger_id="t-1", payload="x")
    await _held_then_started(paused, "trigger")
    assert triggers.pending_events(paused.routines_home, "waiting") == []


async def test_the_next_member_of_a_chain_in_flight_waits_for_the_pause_to_lift(paused):
    lane_routine(paused, "waiting")
    lane = lanes.create(paused.routines_home, name="lane", members=[m("waiting")])
    lane_runs.arm(paused.routines_home, lane, default_on_failure="continue")
    await _held_then_started(paused, "lane")


async def test_a_run_started_by_hand_is_not_held(paused, monkeypatch):
    stub_engine(monkeypatch, FINISHES)
    cfg, _ = load_routine(lane_routine(paused, "clicked"))
    runner = Runner(paused, EventBus())
    assert await runner.fire(cfg, reason="manual")
    await settled(runner)
