"""`kill handle=…` drops a backgrounded call: it leaves the live list at once and never delivers,
its record says the run CHOSE that, and the work behind it is really stopped where the call is a
subprocess and not claimed to be where it is not."""

import os
import signal
import threading
import time
from types import SimpleNamespace

import pytest

from background_builders import (
    STUCK_S,
    background,
    cancel,
    ends,
    join_background,
    observations,
    started,
    stub_util,
)
from helpers import pid_alive, set_capabilities
from rsched.engine.actions import executor
from rsched.engine.loop.control import cancelled_for_turn
from rsched.engine.loop.runtime import run_routine
from rsched.engine.observations.render import format_observation
from rsched.runs.transcript import read_events
from scripted_endpoint import finish, util
from scripted_run import run_scripted, scripted_server


def _cancels(events):
    """What each cancelling turn was told."""
    return [e["payload"] for e in observations(events) if e["payload"]["kind"] == "kill"]


def test_a_cancelled_call_leaves_the_live_list_at_once_and_never_delivers(
        make_routine, scripted, monkeypatch):
    """The other calls deliver and one more may start. The cancelled one finishes its work before
    a later boundary and still delivers nothing: its only record says it was cancelled, which a
    reader must be able to tell from a call the run ran out of turns for."""
    release = threading.Event()

    def handler(action, _ctx):
        if action.get("args"):
            assert release.wait(STUCK_S)
            return f"result {action['args'][0]}"
        release.set()
        join_background()
        return "looked"

    stub_util(monkeypatch, handler)
    _d, _ep, status, _run_dir, events = run_scripted(make_routine, scripted, [
        background(util("websearch", args=["a"], say="One.")),
        background(util("websearch", args=["b"], say="Two.")),
        cancel("bg2"),
        background(util("websearch", args=["c"], say="And one more, after the cancel.")),
        util("list", say="A turn in which all three finish."),
        finish()])
    assert status == "ok"
    [told] = _cancels(events)
    assert told["cancelled"] is True and told["handle"] == "bg2" and told["in_flight"] == ["bg1"]
    assert [p["handle"] for p in started(events)] == ["bg1", "bg2", "bg3"]
    records = {p["handle"]: p for p in ends(events)}
    assert len(ends(events)) == 3
    assert (records["bg1"]["stdout"], records["bg3"]["stdout"]) == ("result a", "result c")
    dropped = records["bg2"]
    assert dropped["cancelled"] is True and dropped["started_turn"] == 2
    assert "abandoned" not in dropped and "stdout" not in dropped


def test_cancelling_a_handle_not_in_flight_names_the_ones_that_are(
        make_routine, scripted, monkeypatch):
    """An addressing mistake is correctable, so the error names the handle asked for and every
    live one."""
    release = threading.Event()

    def handler(_action, _ctx):
        assert release.wait(STUCK_S)

    def finish_releasing():
        release.set()
        return finish()

    stub_util(monkeypatch, handler)
    *_, events = run_scripted(make_routine, scripted, [
        background(util("websearch", args=["a"], say="Backgrounding one.")),
        cancel("bg9"),
        finish_releasing])
    [told] = _cancels(events)
    assert "bg9" in told["error"] and "`bg1`" in told["error"]


def test_a_cancellation_renders_without_a_childs_number():
    """A cancelled call has a handle and no `n`. Rendering it as a killed child would raise,
    and raise again on every resume, which renders each stored observation anew."""
    text = format_observation({
        "kind": "kill", "handle": "bg2", "cancelled": True, "background_kind": "util",
        "brief": "websearch", "had_landed": False, "in_flight": [],
        "note": "`bg2` will NOT deliver its observation and its slot is free."})
    assert "bg2" in text, text
    assert "kill" in text.lower(), text


@pytest.mark.slow
def test_cancelling_a_backgrounded_shell_kills_its_subprocess(make_routine, scripted, monkeypatch):
    """The process a backgrounded `shell` started is gone after the cancel, not merely unread.
    Waits for a real jailed bash to write its pid before cancelling, and for its process group to
    be terminated after."""
    d = make_routine(slug="bgkillshell")
    pidfile, donefile = d / "state" / "bg.pid", d / "state" / "bg.done"

    def wait_for_the_pid(_action, _ctx):
        deadline = time.monotonic() + STUCK_S
        while not (pidfile.exists() and pidfile.read_text(encoding="utf-8").strip()):
            assert time.monotonic() < deadline, "the command never started"
            time.sleep(0.02)

    stub_util(monkeypatch, wait_for_the_pid)
    server = scripted_server(d)
    set_capabilities(d, actions=["shell", "memory_read", "memory_write"])
    scripted([
        background({"say": "Backgrounding a long command.", "kind": "shell", "timeout_s": 300,
                    "command": f"echo $$ > {pidfile}; sleep 120; echo finished > {donefile}"}),
        util("list", say="Letting it start."),
        cancel("bg1"),
        finish()])
    status, run_dir = run_routine(d, server, run_ts="20260708-070000")
    assert status == "ok"
    pid = int(pidfile.read_text(encoding="utf-8"))
    try:
        [told] = _cancels(read_events(run_dir / "transcript.jsonl")[0])
        assert told["cancelled"] is True and told["stopped_work"] is True
        deadline = time.monotonic() + 5
        while pid_alive(pid) and time.monotonic() < deadline:
            time.sleep(0.02)
        assert not pid_alive(pid), "the work was not stopped"
        assert not donefile.exists(), "the command ran to completion: undelivered, not stopped"
    finally:
        if pid_alive(pid):
            os.kill(pid, signal.SIGKILL)


def test_cancelling_a_read_stops_only_the_delivery_and_says_so(
        make_routine, scripted, monkeypatch):
    """A read runs in the interpreter, which cannot be interrupted: the cancel claims no stop, the
    read runs to its end, and what it read never reaches the run."""
    release, finished = threading.Event(), threading.Event()

    def slow_read(action, _ctx):
        assert release.wait(STUCK_S)
        finished.set()
        return {"kind": "read_file", "path": action["path"], "content": "nobody reads it"}

    def land(_action, _ctx):
        release.set()
        join_background()

    monkeypatch.setitem(executor.DISPATCH, "read_file", slow_read)
    stub_util(monkeypatch, land)
    _d, ep, status, _run_dir, events = run_scripted(make_routine, scripted, [
        background({"say": "Backgrounding a read.", "kind": "read_file", "path": "main.md"}),
        cancel("bg1"),
        util("list", say="A turn in which it finishes unread."),
        util("list", say="And another boundary."),
        finish()])
    assert status == "ok"
    [told] = _cancels(events)
    assert told["stopped_work"] is False
    assert finished.is_set(), "the read never ran to its end"
    assert [p.get("cancelled") for p in ends(events)] == [True]
    assert "nobody reads it" not in str([call["messages"] for call in ep.calls])


def test_the_cancel_check_is_keyed_by_handle_not_by_the_turn_that_started_it():
    """A background call outlives its starting turn, so a check keyed by turn could never reach
    it: its own stop decides. A context with neither a stop nor a run dir is never cancelled."""
    stop = threading.Event()
    check = cancelled_for_turn(SimpleNamespace(background_stop=stop.is_set, turn=7,
                                               root_run_dir=None))
    assert check() is False
    stop.set()
    assert check() is True
    assert cancelled_for_turn(SimpleNamespace(turn=7, root_run_dir=None))() is False
