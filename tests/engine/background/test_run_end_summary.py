"""What a run's SUMMARY says about a background call it never read. The run concluded without that
evidence and cannot flag what it never saw. The two losses are worded apart: a call still running
at the end LOST its result, one that landed after the last turn HAS a result, in the transcript,
that nobody read."""

import threading
from types import SimpleNamespace

import pytest

from background_builders import STUCK_S, background, ends, join_background, stub_util
from rsched.engine.background import calls, wording
from scripted_endpoint import finish, util
from scripted_run import run_scripted

UNREAD_PHRASE = "LANDED after this run's last turn and were never read"
ABANDONED_PHRASE = "still running at run end"


def _call(handle, kind, brief):
    """A settled call, as `settle_note` reads one."""
    return SimpleNamespace(handle=handle, kind=kind, brief=brief)


def test_nothing_unread_and_nothing_abandoned_is_no_line_at_all():
    """The ordinary run: a bracket on every summary would teach its reader to skip brackets."""
    assert wording.settle_note(unread=[], abandoned=[]) == ""


def test_the_two_losses_get_two_different_sentences():
    """A lost result and an unread one differ in what a reader can do, and the unread line
    points at the transcript row that holds the result."""
    unread_only = wording.settle_note(
        unread=[_call("bg1", "util", "websearch")], abandoned=[])
    abandoned_only = wording.settle_note(
        unread=[], abandoned=[_call("bg2", "llm", "summarise")])

    assert UNREAD_PHRASE in unread_only
    assert ABANDONED_PHRASE not in unread_only
    assert "Their results are NOT lost" in unread_only, unread_only
    assert "`unread`" in unread_only, (
        "the landed line must point at the transcript row that HAS the result — otherwise the "
        "operator is told something was missed and not where to find it")

    assert ABANDONED_PHRASE in abandoned_only
    assert UNREAD_PHRASE not in abandoned_only
    assert "Their results are lost" in abandoned_only, abandoned_only


def test_each_line_names_how_many_and_which_handles():
    """Each loss is counted, and each call named by its handle, its kind and what it was
    doing."""
    note = wording.settle_note(
        unread=[_call("bg1", "util", "websearch"), _call("bg3", "read_file", "docs/x.md")],
        abandoned=[_call("bg2", "script", "crunch")])
    assert "2 background action(s)" in note, note
    assert "1 background action(s)" in note, note
    for needle in ("`bg1` (util: websearch)", "`bg3` (read_file: docs/x.md)",
                   "`bg2` (script: crunch)"):
        assert needle in note, (needle, note)


def test_both_losses_in_one_run_are_two_lines_not_one():
    """A run with both losses gets one bracketed line for each."""
    note = wording.settle_note(
        unread=[_call("bg1", "util", "a")], abandoned=[_call("bg2", "util", "b")])
    lines = note.splitlines()
    assert len(lines) == 2, note
    assert all(line.startswith("[") and line.endswith("]") for line in lines), note


@pytest.fixture
def gated(monkeypatch):
    """Two events a test drives: a `gate` call lands when `release` is set, a `hang` call never
    does while the run lasts."""
    gate = SimpleNamespace(release=threading.Event(), hang=threading.Event())

    def handler(action, _ctx):
        held = (action.get("args") or [""])[0]
        if held == "gate":
            assert gate.release.wait(STUCK_S)
            return "the gated result"
        if held == "hang":
            gate.hang.wait(STUCK_S)
            return "never seen"
        gate.release.set()
        join_background()
        return "looked"

    stub_util(monkeypatch, handler)
    yield gate
    gate.release.set()
    gate.hang.set()


def _gate_call():
    return background(util("websearch", args=["gate"], say="Backgrounding a fetch."))


def _hang_call():
    return background(util("llm-complete", args=["hang"], say="Backgrounding a slow one."))


def test_a_call_that_landed_unread_is_named_in_the_summary(make_routine, scripted, gated):
    """The call lands while the finish turn is being written, after the last boundary: the
    summary names it, and the transcript row it points to holds the real result."""
    def finish_once_it_landed():
        gated.release.set()
        join_background()
        return finish()

    _d, _ep, status, run_dir, events = run_scripted(
        make_routine, scripted, [_gate_call(), finish_once_it_landed])
    assert status == "ok"
    result = (run_dir / "result.md").read_text(encoding="utf-8")
    assert UNREAD_PHRASE in result and "`bg1` (util: websearch)" in result
    assert ABANDONED_PHRASE not in result
    [row] = ends(events)
    assert row["unread"] is True and row["stdout"] == "the gated result"


def test_a_run_that_read_everything_gets_no_background_line(make_routine, scripted, gated):
    """A call delivered at a boundary is an ordinary observation, not a loss."""
    _d, _ep, status, run_dir, events = run_scripted(make_routine, scripted, [
        _gate_call(), util("list", say="It lands during this turn."), finish()])
    assert status == "ok"
    assert "background action(s)" not in (run_dir / "result.md").read_text(encoding="utf-8")
    [row] = ends(events)
    assert "unread" not in row and row["stdout"] == "the gated result"


def test_a_landed_call_and_a_running_one_are_reported_as_two_losses(
        make_routine, scripted, gated, monkeypatch):
    """One result exists unread and the other is gone. The run waits `SETTLE_SECONDS` for calls in
    flight, shortened here."""
    monkeypatch.setattr(calls, "SETTLE_SECONDS", 0.2)

    def finish_releasing():
        gated.release.set()
        [landing] = [t for t in threading.enumerate() if t.name == calls.booking.parking_key("bg1")]
        landing.join(STUCK_S)
        return finish()

    _d, _ep, status, run_dir, events = run_scripted(
        make_routine, scripted, [_gate_call(), _hang_call(), finish_releasing])
    assert status == "ok"
    result = (run_dir / "result.md").read_text(encoding="utf-8")
    assert UNREAD_PHRASE in result and ABANDONED_PHRASE in result
    assert "`bg1` (util: websearch)" in result and "`bg2` (util: llm-complete)" in result
    rows = ends(events)
    assert [p["handle"] for p in rows if p.get("unread")] == ["bg1"]
    assert [p["handle"] for p in rows if p.get("abandoned")] == ["bg2"]
