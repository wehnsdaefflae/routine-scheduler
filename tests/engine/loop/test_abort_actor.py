"""An aborted run NAMES the actor that stopped it: a person, its parent run, a signal, or nobody
that left a record."""

from __future__ import annotations

import os
import threading
from types import SimpleNamespace

import pytest

from helpers import health_events, server_for
from rsched.core.paths import atomic_write_json, read_json
from rsched.engine.children import manager
from rsched.engine.loop import control
from rsched.engine.loop.runtime import run_routine
from rsched.runs import abortmark
from rsched.runs.transcript import read_events
from scripted_endpoint import finish, spawn
from scripted_run import PARENT

TS = "20261023-120000"


@pytest.fixture(autouse=True)
def _no_stale_signal():
    """The signal record is process-wide, like the abort flag it accompanies — and one test
    process serves many runs, so each test starts with nothing recorded.
    """
    abortmark.forget()
    yield
    abortmark.forget()


# -- the vocabulary and its sentences ------------------------------------------------------


@pytest.mark.parametrize(("actor", "reason", "expected", "cause"), [
    ("user", "aborted from the run page",
     "Run aborted by the user — aborted from the run page.", "user_abort"),
    ("parent", "the parent run killed this child run",
     "Run aborted by the parent run — the parent run killed this child run.", "parent_kill"),
    ("signal", "SIGTERM to the engine process",
     "Run aborted by a signal to the engine process — SIGTERM to the engine process.",
     "signal_kill"),
    ("user", "", "Run aborted by the user.", "user_abort"),
])
def test_each_actor_has_its_own_sentence_and_cause(actor, reason, expected, cause):
    mark = abortmark.Abort(actor, reason)
    assert mark.sentence == expected
    assert mark.cause == cause


def test_an_unrecorded_abort_says_so_instead_of_guessing():
    """The honest residue: no door wrote, no handler caught, no parent killed. It must read as
    "nobody established this", never as the likelier story: `unknown` only discriminates while
    it keeps meaning exactly this.
    """
    mark = abortmark.Abort("unknown", "")
    assert mark.sentence == "Run aborted by an unrecorded signal (no actor left a record)."
    assert mark.cause == "unknown"
    assert "user" not in mark.sentence and "daemon" not in mark.sentence


# -- the breadcrumb ------------------------------------------------------------------------


def test_the_mark_is_read_back_for_this_process(tmp_path):
    abortmark.write(tmp_path, actor="user", reason="from the console", pid=os.getpid())
    mark = read_json(tmp_path / abortmark.MARK_FILE)
    assert mark["actor"] == "user" and mark["pid"] == os.getpid() and mark["ts"]
    assert abortmark.resolve(tmp_path) == abortmark.Abort("user", "from the console")


def test_a_mark_naming_another_process_is_not_about_this_leg(tmp_path):
    """A resume reuses the run dir and the run id: a mark left by an abort that never landed
    must not attribute a LATER leg's ending. A new leg is a new process."""
    abortmark.write(tmp_path, actor="user", reason="an earlier leg", pid=os.getpid() + 1)
    assert abortmark.resolve(tmp_path) == abortmark.Abort("unknown", "")


def test_a_mark_that_was_never_written_reads_unknown(tmp_path):
    """Two ways a breadcrumb fails to exist, one contract. A door that cannot name the process
    writes nothing (an unstamped mark is indistinguishable from a stale one, and a wrong
    attribution is worse than `unknown`), and a write that RAISES never blocks the abort it
    describes — best-effort, exactly like the shutdown mark."""
    abortmark.write(tmp_path, actor="user", reason="no pid known", pid=None)
    assert not (tmp_path / abortmark.MARK_FILE).exists()
    abortmark.write(tmp_path / "nope" / "deeper", actor="user", reason="x", pid=os.getpid())
    assert abortmark.resolve(tmp_path) == abortmark.Abort("unknown", "")


def test_the_parents_kill_outranks_a_mark_and_the_process_flag(tmp_path):
    """A signal aborts every loop in the process; a child's own event is the one fact only its
    parent set, so for that child the parent is the actor whatever else was recorded.
    """
    abortmark.write(tmp_path, actor="user", reason="the root run's cancel", pid=os.getpid())
    event = abortmark.AbortEvent()
    event.set("the parent run killed this child run")
    assert abortmark.resolve(tmp_path, event) == abortmark.Abort(
        "parent", "the parent run killed this child run")


def test_a_stop_without_a_reason_still_names_the_parent(tmp_path):
    """Only a parent holds a child's event, so a set one names the actor without a word from it.
    No door stamped a time, so no wait is claimed."""
    event = threading.Event()
    event.set()
    mark = abortmark.resolve(tmp_path, event)
    assert (mark.actor, mark.unseen_s) == ("parent", None)
    assert mark.reason == "the parent run stopped this child run"


def test_the_first_reason_set_on_an_event_wins():
    """A child killed deliberately must not be relabelled by the parent's exit sweep moments
    later (`kill` then `kill_all` both set the same event).
    """
    event = abortmark.AbortEvent()
    event.set("the parent run killed this child run")
    event.set("parent run finished (ok)")
    assert event.reason == "the parent run killed this child run"
    assert event.is_set()


def test_a_signal_handler_records_itself_then_raises_the_flag(tmp_path, monkeypatch):
    """What `run-once`'s Ctrl-C installs: record WHO, then raise the flag — in that order,
    because the flag ends the run and the record is its only witness."""
    monkeypatch.setitem(control._ABORT, "flag", False)
    control.signalled("user", "interrupted at the terminal (Ctrl-C)")
    assert control._ABORT["flag"] is True
    assert abortmark.resolve(tmp_path) == abortmark.Abort(
        "user", "interrupted at the terminal (Ctrl-C)")


def test_the_first_signal_wins_over_a_later_one(tmp_path, monkeypatch):
    """A second signal arriving while the run closes out must not rewrite the attribution."""
    monkeypatch.setitem(control._ABORT, "flag", False)
    control.signalled("user", "interrupted at the terminal (Ctrl-C)")
    control.signalled("signal", "SIGTERM to the engine process")
    assert abortmark.resolve(tmp_path).reason == "interrupted at the terminal (Ctrl-C)"


def test_a_door_that_wrote_a_mark_outranks_the_signal_it_sent(tmp_path, monkeypatch):
    """Both exist on a console cancel: the daemon's SIGTERM reaches the handler, and the door
    wrote first. The door knows WHO asked; the handler only knows a signal arrived.
    """
    monkeypatch.setitem(control._ABORT, "flag", False)
    abortmark.write(tmp_path, actor="user", reason="aborted from the run page",
                    pid=os.getpid())
    control.signalled("signal", "SIGTERM to the engine process")
    assert abortmark.resolve(tmp_path) == abortmark.Abort("user", "aborted from the run page")


# -- the engine's close-out ----------------------------------------------------------------


def test_the_finish_names_the_actor_the_door_recorded(make_routine, scripted):
    """End to end: a door marks the run, the abort lands, and the finish text, the finish
    payload and result.md all name the user — no disjunction anywhere."""
    d = make_routine(slug="actor-user")
    run_dir = d / "runs" / TS
    run_dir.mkdir(parents=True)
    abortmark.write(run_dir, actor="user", reason="aborted from the run page", pid=os.getpid())

    def act_then_abort():
        control._ABORT["flag"] = True
        return finish(summary="never reached")

    scripted([act_then_abort])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    assert status == "aborted"
    events, _ = read_events(run_dir / "transcript.jsonl")
    payload = events[-1]["payload"]
    assert payload["status"] == "aborted"
    assert payload["summary"].startswith(
        "Run aborted by the user — aborted from the run page.")
    assert (payload["actor"], payload["cause"]) == ("user", "user_abort")
    assert "user/daemon" not in payload["summary"]
    assert (run_dir / "result.md").read_text(encoding="utf-8").startswith(
        "Run aborted by the user — aborted from the run page.")
    # countable by actor on the health stream too, in the reap's own vocabulary
    rows = health_events(d.parent, event="run_failed", run_id=f"actor-user:{TS}")
    assert rows and rows[-1]["cause"] == "user_abort"


def test_an_abort_nobody_recorded_finishes_honestly(make_routine, scripted):
    """No breadcrumb, no handler, no parent. The run says that plainly, keeps the `aborted` status,
    and files `unknown` rather than naming a suspect."""
    def abort_before_the_first_turn():
        control._ABORT["flag"] = True
        return finish(summary="never reached")

    d = make_routine(slug="actor-none")
    scripted([abort_before_the_first_turn])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    assert status == "aborted"
    events, _ = read_events(run_dir / "transcript.jsonl")
    payload = events[-1]["payload"]
    assert payload["summary"].startswith(
        "Run aborted by an unrecorded signal (no actor left a record).")
    assert (payload["actor"], payload["cause"]) == ("unknown", "unknown")
    assert read_json(run_dir / "status.json")["state"] == "aborted"
    rows = health_events(d.parent, event="run_failed", run_id=f"actor-none:{TS}")
    assert rows and rows[-1]["cause"] == "unknown"


def test_a_signalled_abort_names_the_signal(make_routine, scripted):
    """What `rsched engine-run`'s SIGTERM handler leaves behind when no door wrote a mark — a
    supervisor stop or a deploy. The handler is the only witness a signal has.
    """
    d = make_routine(slug="actor-signal")
    scripted([lambda: (control.signalled("signal", "SIGTERM to the engine process"),
                       finish(summary="never reached"))[1]])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    assert status == "aborted"
    events, _ = read_events(run_dir / "transcript.jsonl")
    payload = events[-1]["payload"]
    assert payload["summary"].startswith("Run aborted by a signal to the engine process")
    assert (payload["actor"], payload["cause"]) == ("signal", "signal_kill")


def test_a_killed_child_names_its_parent(make_routine, scripted, monkeypatch):
    """The actor that is knowable in-process: the parent's `kill` sets the child's own event
    with the reason on it, and the child's close-out reads it from there.
    """
    # the child is blocked until the parent finishes, so the kill's join always runs out
    monkeypatch.setattr(manager, "KILL_JOIN_S", 0.3)
    released = threading.Event()

    def sleepy():
        released.wait(20)
        return finish(summary="should never land")

    def release_and_finish():
        released.set()
        return finish(summary="killed the slowpoke")

    d = make_routine(slug="actor-parent")
    scripted([
        (PARENT, spawn("CHILD-K: sleep.", label="slow")),
        ("CHILD-K", sleepy),
        (PARENT, {"say": "Killing it.", "kind": "kill", "n": 1}),
        (PARENT, release_and_finish),
    ])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    assert status == "ok"
    events, _ = read_events(run_dir / "transcript.jsonl")
    killed = next(e["payload"] for e in events if e["type"] == "observation"
                  and e["payload"]["kind"] == "kill")
    assert killed.get("killed") or killed.get("already_finished")
    end = next(e for e in events if e["type"] == "child_end")
    assert end["payload"]["status"] == "aborted"
    child, _ = read_events(run_dir / "sub" / "1" / "transcript.jsonl")
    payload = child[-1]["payload"]
    assert payload["summary"].startswith(
        "Run aborted by the parent run — the parent run killed this child run.")
    assert (payload["actor"], payload["cause"]) == ("parent", "parent_kill")


# -- the doors -----------------------------------------------------------------------------


def test_the_cli_door_marks_the_run_before_signalling(cli_server, make_routine, capsys):
    """`rsched abort`: the mark is written for the pid it is about to signal, whatever the
    signal then achieves (here the pid is dead, so the abort reports failure — and the
    breadcrumb is still the record of who asked).
    """
    from rsched.cli import live_runs

    d = make_routine(slug="cli-abortee")
    run_dir = d / "runs" / "20260716-200000"
    run_dir.mkdir(parents=True)
    atomic_write_json(run_dir / "status.json", {
        "run_id": "cli-abortee:20260716-200000", "state": "running", "pid": 999_999_999,
        "started": "20260716-200000", "updated": "2026-07-16T20:00:00+00:00",
        "turn": 1, "usage": {}, "elapsed_s": 1})
    assert live_runs.cmd_abort(SimpleNamespace(run_id="cli-abortee")) == 1
    capsys.readouterr()
    mark = read_json(run_dir / abortmark.MARK_FILE)
    assert mark["actor"] == "user" and mark["pid"] == 999_999_999
    assert "rsched abort" in mark["reason"]


@pytest.mark.asyncio
async def test_the_web_door_marks_the_run_before_signalling(tmp_path):
    """`abort_with_fallback` is the ONE sequence the run page, a conversation's stop and a
    background task's cancel share, so the breadcrumb is written there — before either kill
    path, with the reason naming the door."""
    from rsched.web.runs.abort import abort_with_fallback

    run_dir = tmp_path / "runs" / TS
    run_dir.mkdir(parents=True)
    atomic_write_json(run_dir / "status.json", {"run_id": f"webbed:{TS}", "state": "running",
                                                "pid": 4242})
    order: list[str] = []

    class _Runner:
        server = SimpleNamespace()   # no homes set → active_runs.home_of reads "routines"

        async def abort(self, run_id: str, home: str, *, await_grace: bool = True) -> bool:
            order.append(f"abort:{run_id}@{home}")
            order.append("released" if not await_grace else "held")
            order.append("marked" if (run_dir / abortmark.MARK_FILE).exists() else "unmarked")
            return True

    assert await abort_with_fallback(
        _Runner(), f"webbed:{TS}", run_dir, "aborted from the run page") is True
    assert order == [f"abort:webbed:{TS}@routines", "released", "marked"]
    mark = read_json(run_dir / abortmark.MARK_FILE)
    assert (mark["actor"], mark["reason"], mark["pid"]) == (
        "user", "aborted from the run page", 4242)


@pytest.mark.asyncio
async def test_a_terminal_run_is_neither_marked_nor_signalled(tmp_path):
    """A finished run's status.json keeps its last pid, which the kernel may have handed on.
    The existing guard refuses the abort; the mark must not be written either.
    """
    from rsched.web.runs.abort import abort_with_fallback

    run_dir = tmp_path / "runs" / TS
    run_dir.mkdir(parents=True)
    atomic_write_json(run_dir / "status.json", {"run_id": f"donezo:{TS}", "state": "finished",
                                                "outcome": "ok", "pid": 4242})

    class _Runner:
        async def abort(self, run_id: str, home: str, *, await_grace: bool = True) -> bool:
            raise AssertionError("a terminal run must never be signalled")

    assert await abort_with_fallback(_Runner(), f"donezo:{TS}", run_dir) is False
    assert not (run_dir / abortmark.MARK_FILE).exists()
