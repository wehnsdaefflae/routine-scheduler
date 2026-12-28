"""A run held inside one step checks none of its own limits, so the daemon looks from outside and ends
it. What it must never end is a run that is merely slow, or one that waits for a person."""

import json

import pytest

from daemon_builders import HOLDS, settled, stub_engine, until
from helpers import health_events, live, tmp_server
from rsched.config import load_routine
from rsched.core.paths import atomic_write_json
from rsched.daemon.events import EventBus
from rsched.daemon.runner import Runner
from rsched.daemon.watches import stuck
from rsched.runs.registry import read_run

SHELL = {"kind": "shell", "command": "true", "timeout_s": 60}


def _pulse(state: str, action: dict) -> str:
    """A stub engine's writes up to the step it is then held in."""
    row = json.dumps({"type": "assistant_action", "payload": action})
    return (f"echo x >> legs; printf '%s\\n' '{row}' >> runs/{{TS}}/transcript.jsonl; "
            f"printf '{{\"state\": \"{state}\", \"pid\": 1}}' > runs/{{TS}}/status.json; ")


@pytest.fixture
def held(make_routine, tmp_path, monkeypatch):
    """Start a run held in a step, and look at it `after` seconds of quiet: the runner, the run and
    the watch."""
    async def go(state: str, action: dict, *, after: float):
        cfg, _ = load_routine(make_routine(slug="heldrun"))
        stub_engine(monkeypatch, _pulse(state, action) + "touch held; " + HOLDS)
        runner = Runner(tmp_server(tmp_path, create=False), EventBus())
        await runner.fire(cfg)
        await until((cfg.dir / "held").exists)
        clock = [1000.0]
        monkeypatch.setattr(stuck, "monotonic", lambda: clock[0])
        watch, run = stuck.StuckWatch(runner), live(runner, "heldrun")
        await watch.check()
        clock[0] += after
        return cfg, runner, run, watch
    return go


async def _finish(cfg, runner) -> None:
    (cfg.dir / "release").touch()
    await settled(runner)


async def test_a_run_held_in_a_step_is_ended_and_says_why(held):
    """It is not started again by itself: it would be held in the same step. A person's message it
    never read stays for the next run."""
    cfg, runner, run, watch = await held("running", SHELL, after=60 + stuck.GRACE_S)
    atomic_write_json(cfg.dir / "inbox" / "msg-1.json", {"text": "read me", "via": "web"})
    await watch.check()
    await settled(runner)
    ended = read_run(run.run_dir, "heldrun")
    assert ended.state == "failed"
    assert "stuck" in ended.summary and "`shell` step with a limit of 60 seconds" in ended.summary
    home = runner.server.routines_home
    assert [e["run_id"] for e in health_events(home, event="run_stalled")] == [run.run_id]
    assert [e["cause"] for e in health_events(home, event="orphaned_run")] == ["stalled"]
    assert (cfg.dir / "legs").read_text().split() == ["x"]
    assert (cfg.dir / "inbox" / "msg-1.json").is_file()


@pytest.mark.parametrize(("state", "after"), [
    ("running", 60 + stuck.GRACE_S - 1), ("waiting_user", 1e6), ("paused", 1e6)])
async def test_a_slow_run_and_one_that_waits_for_a_person_are_left_alone(held, state, after):
    cfg, runner, run, watch = await held(state, SHELL, after=after)
    await watch.check()
    assert not run.stalled
    await _finish(cfg, runner)
    assert health_events(runner.server.routines_home, event="run_stalled") == []


@pytest.mark.parametrize("where", ["transcript.jsonl", "sub/2/sub/1/llm-tasks.jsonl"])
async def test_a_run_that_still_writes_is_moving(held, where):
    """A child's writes are its parent's sign of life: the parent only waits for it."""
    cfg, runner, run, watch = await held("running", {"kind": "child"}, after=1e6)
    written = run.run_dir / where
    written.parent.mkdir(parents=True, exist_ok=True)
    with written.open("a") as stream:
        stream.write("{}\n")
    await watch.check()
    assert not run.stalled
    await _finish(cfg, runner)


@pytest.mark.parametrize(("rows", "allowed"), [
    ([SHELL], 60 + stuck.GRACE_S),
    ([{"kind": "shell"}], 120 + stuck.GRACE_S),
    ([{"kind": "delete", "timeout_s": 5}], stuck.NO_LIMIT_S),
    ([], stuck.NO_LIMIT_S)])
def test_a_step_may_take_its_own_limit_and_some(tmp_path, rows, allowed):
    path = tmp_path / "transcript.jsonl"
    path.write_text("".join(json.dumps({"type": "assistant_action", "payload": r}) + "\n"
                            for r in rows))
    assert stuck._step(path)[1] == allowed


def test_a_step_that_ended_lends_its_limit_to_nothing(tmp_path):
    """After the observation the run is in a model call, which may take far longer."""
    path = tmp_path / "transcript.jsonl"
    path.write_text(json.dumps({"type": "assistant_action", "payload": SHELL}) + "\n"
                    + json.dumps({"type": "observation", "payload": {"kind": "shell"}}) + "\n")
    assert stuck._step(path)[1] == stuck.NO_LIMIT_S
