"""The legs a reap opens by itself: one for a person's message that landed too late to be read,
one retry for a run the kernel killed. Neither can become a loop, and a run somebody cancelled
gets neither.
"""

import json
import signal

import pytest

from daemon_builders import FINISHES, settled, stub_engine, until
from helpers import abort_live, health_events, live, tmp_server
from rsched.config import load_routine
from rsched.core.paths import atomic_write_json
from rsched.daemon import engine_process
from rsched.daemon.events import EventBus
from rsched.daemon.runner import Runner
from rsched.daemon.runner_reap import stranded_input
from rsched.runs.registry import read_run
from rsched.scheduling import pause

USER = {"text": "also do X", "ts": "t", "via": "conversation"}
REPORT = {"text": "REPORT R999", "ts": "t", "via": "report", "report": "R999", "from": "sender"}


@pytest.fixture
def ran(make_routine, tmp_path, monkeypatch):
    """Run a routine whose engine is `script`, each leg leaving a line in `legs`, until nothing
    is left to run: the routine's directory and the number of legs. The fifth leg empties the
    inbox, so a message that wrongly opens leg after leg is a wrong count and not a hang."""
    async def go(script, *inbox, paused=False):
        cfg, _ = load_routine(make_routine(slug="legged"))
        for i, message in enumerate(inbox):
            atomic_write_json(cfg.dir / "inbox" / f"msg-{i}-{message['via']}.json", message)
        server = tmp_server(tmp_path, create=False)
        pause.set_paused(server, paused)
        stub_engine(monkeypatch, 'echo x >> legs; [ "$(wc -l < legs)" -lt 5 ] || rm -f inbox/*; '
                    + script)
        runner = Runner(server, EventBus())
        await runner.fire(cfg)
        await settled(runner)
        return cfg.dir, len((cfg.dir / "legs").read_text().splitlines())
    return go


async def test_a_stranded_user_message_opens_one_more_leg(ran):
    """The message raced the finish. Once the second leg read it nothing re-opens again, and a
    report beside it, which waits for the schedule, is left alone."""
    read_it = 'if [ "$(wc -l < legs)" -ge 2 ]; then rm -f inbox/*conversation.json; fi; '
    d, legs = await ran(read_it + FINISHES, USER, REPORT)
    assert legs == 2
    assert [p.name for p in (d / "inbox").glob("msg-*.json")] == ["msg-1-report.json"]


async def test_a_waiting_report_alone_wakes_nothing(ran):
    d, legs = await ran(FINISHES, REPORT)
    assert legs == 1
    assert list((d / "inbox").glob("msg-*report.json"))


async def test_a_pause_holds_the_stranded_wake_and_keeps_the_message(ran):
    d, legs = await ran(FINISHES, USER, paused=True)
    assert legs == 1
    assert list((d / "inbox").glob("msg-*conversation.json"))


@pytest.mark.parametrize("paused", [False, True])
async def test_a_kernel_killed_run_is_retried_in_place_exactly_once(ran, paused):
    """The marker caps the retry, so a run that dies the same way again stays failed. The pause
    does not hold it: it is the one recovery the run is owed."""
    d, legs = await ran("kill -9 $$", paused=paused)
    assert legs == 2
    [run_dir] = (d / "runs").iterdir()
    assert (run_dir / "sigkill-retry.json").is_file()
    assert read_run(run_dir, "legged").state == "failed"
    [note] = [json.loads(p.read_text(encoding="utf-8"))
              for p in (d / "inbox").glob("msg-*.json")]
    assert "AUTOMATIC RECOVERY" in note["text"]
    assert note["via"] == "background"             # the one channel a resumed leg's boot drains
    assert [e["event"] for e in health_events(d.parent, routine="legged")] == [
        "orphaned_run", "orphaned_run"]


@pytest.mark.parametrize("ignores_term", [False, True])
async def test_a_run_somebody_cancelled_is_filed_as_canceled_and_never_retried(
        make_routine, tmp_path, monkeypatch, ignores_term):
    """An abort escalated to SIGKILL leaves the exit code of a kernel kill, so what tells them
    apart is who asked. The exit status is a field of the event, because "did anything die by
    signal?" must be answerable by a filter."""
    cfg, _ = load_routine(make_routine(slug="cancelee"))
    script = "trap '' TERM; echo x >> legs; while true; do sleep 0.01; done"
    stub_engine(monkeypatch, script if ignores_term else "echo x >> legs; sleep 60")
    monkeypatch.setattr(engine_process, "KILL_GRACE_S", 0.2 if ignores_term else 10)
    server = tmp_server(tmp_path, create=False)
    runner = Runner(server, EventBus())
    await runner.fire(cfg)
    run = live(runner, "cancelee")
    await until(lambda: run.proc is not None and (cfg.dir / "legs").exists())
    assert await abort_live(runner, "cancelee") is True
    await settled(runner)
    assert (cfg.dir / "legs").read_text() == "x\n"
    assert not (run.run_dir / "sigkill-retry.json").exists()
    [event] = health_events(server.routines_home, routine="cancelee")
    assert (event["event"], event["run_id"]) == ("run_canceled", run.run_id)
    assert event["rc"] == -(signal.SIGKILL if ignores_term else signal.SIGTERM)
    assert f"engine exited rc={event['rc']}" in event["detail"]


@pytest.mark.parametrize(("home", "asked", "answered", "stranded"), [
    ("conversations", True, True, True),
    ("routines", True, True, False),          # a routine's answer waits for its next fire
    ("conversations", False, True, False),    # the question is gone: nobody would read it
    ("conversations", True, False, False),
])
def test_only_a_conversations_live_question_is_re_opened_for_its_answer(tmp_path, home, asked,
                                                                        answered, stranded):
    """A conversation has no next fire, so an answer filed during its last turn would wait for
    ever."""
    if asked:
        atomic_write_json(tmp_path / "questions" / "pending" / "q-1.json", {"qid": "q-1"})
    if answered:
        atomic_write_json(tmp_path / "inbox" / "answer-q-1.json", {"qid": "q-1", "text": "weekly"})
    assert stranded_input(tmp_path, home) is stranded
