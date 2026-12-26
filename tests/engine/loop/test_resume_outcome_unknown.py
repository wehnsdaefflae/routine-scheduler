"""A leg that died between an action and its observation leaves an outcome nobody knows; the leg
that takes over is told so, once, and the note grounds nothing."""

from __future__ import annotations

import pytest

from helpers import server_for, transcript_events
from rsched.engine.actions import route
from rsched.engine.finish.donothing import grounding_from
from rsched.engine.loop.history import replay_messages, seen_paths
from rsched.engine.loop.runtime import run_routine
from scripted_endpoint import finish, util, write_file

TS = "20260701-070000"

#: The payload kind the engine writes for an action whose result was never recorded.
KIND = "outcome_unknown"


def _die(*_args, **_kwargs):
    """The process ending mid-dispatch. A BaseException, so no `except Exception` in the
    engine turns it into an orderly failure with an observation attached.
    """
    raise KeyboardInterrupt("killed between the two events")


def _unknowns(run_dir) -> list[dict]:
    return [e for e in transcript_events(run_dir) if e["type"] == "observation"
            and (e.get("payload") or {}).get("kind") == KIND]


def _user_text(messages: list[dict]) -> str:
    return "\n".join(m["content"] for m in messages if m["role"] == "user")


#: What a resumed leg must script to reach its own `finish`. The dead action got no
#: observation and the unknown-outcome note deliberately grounds nothing, so the leg's
#: `executed_actions` is 0 and the finish gate's fabrication guard defers an ok-finish as a
#: hallucinated completion — correctly. One real action first is therefore not test
#: scaffolding but the behaviour the note asks for: CHECK the effect, then conclude.
def _checks_then_finishes() -> list[dict]:
    return [write_file("state/checked-the-effect.txt"), finish()]


def _interrupted(d, server, scripted, monkeypatch, action: dict):
    """Leg one: `action` lands, the process dies before its observation is written."""
    scripted([action, finish()])
    monkeypatch.setattr(route, "dispatch_action", _die)
    with pytest.raises(KeyboardInterrupt):
        run_routine(d, server, run_ts=TS)
    monkeypatch.undo()
    events = transcript_events(d / "runs" / TS)
    assert events[-1]["type"] == "assistant_action", "the kill must leave a dangling action"
    assert events[-1]["payload"]["kind"] == action["kind"]


# --- the boot-time detection and the unknown-outcome observation ---------------------------

def test_a_resumed_leg_is_told_its_last_action_may_already_have_happened(
        make_routine, scripted, monkeypatch):
    """It reads that the outcome is UNKNOWN, where an action with no result at all would look like
    one that did nothing."""
    d = make_routine(slug="unknown")
    server = server_for(d)
    _interrupted(d, server, scripted, monkeypatch, util("web-request", ["--post"]))

    ep = scripted(_checks_then_finishes())
    status, run_dir = run_routine(d, server, run_ts=TS, resume_from=TS)
    assert status == "ok"
    assert len(_unknowns(run_dir)) == 1, "exactly one observation answers the dangling action"

    told = _user_text(ep.calls[0]["messages"])
    assert "UNKNOWN" in told
    assert "may or may not have taken effect" in told
    assert "check its effect" in told
    assert "util" in told                       # it names WHICH action is in doubt
    # an event on the dead action's own turn, so a later resume replays it instead of
    # writing it afresh
    events = transcript_events(run_dir)
    action = next(e for e in events if e["type"] == "assistant_action")
    [unknown] = _unknowns(run_dir)
    assert unknown["turn"] == action["turn"]
    assert events.index(unknown) == events.index(action) + 1
    assert "may or may not have taken effect" in _user_text(replay_messages(events)[0])


def test_a_second_resume_does_not_add_a_second_observation(
        make_routine, scripted, monkeypatch):
    """Derived from the transcript, never from a flag: after the first resume the transcript no
    longer ends in an unanswered action, so the detection has nothing to fire on."""
    d = make_routine(slug="unknown")
    server = server_for(d)
    _interrupted(d, server, scripted, monkeypatch, write_file("state/x.txt"))

    scripted(_checks_then_finishes())
    run_routine(d, server, run_ts=TS, resume_from=TS)
    scripted(_checks_then_finishes())
    _status, run_dir = run_routine(d, server, run_ts=TS, resume_from=TS)
    assert len(_unknowns(run_dir)) == 1


def test_a_run_that_finished_normally_gets_no_such_observation(
        make_routine, scripted, monkeypatch):
    """The negative that matters most: a `finish` writes no observation and needs none, so
    every ordinary run — and every conversation follow-up leg — ends in an unanswered action
    by construction. A detection that fired there would tell every resumed conversation its
    finish may not have happened."""
    d = make_routine(slug="unknown")
    server = server_for(d)
    scripted([write_file("state/x.txt"), finish()])
    assert run_routine(d, server, run_ts=TS)[0] == "ok"

    scripted([finish()])
    _status, run_dir = run_routine(d, server, run_ts=TS, resume_from=TS)
    assert _unknowns(run_dir) == []


# --- the guards the resume rebuilds treat it as executing nothing -------------------------

def test_the_unknown_outcome_grounds_nothing_and_shows_no_path(
        make_routine, scripted, monkeypatch):
    """It records the ABSENCE of a result. Counting it would let a resumed leg pass the
    fabrication guard on an action nobody knows ran, and grounding its path would make
    `write_file` believe a file had been read."""
    d = make_routine(slug="unknown")
    server = server_for(d)
    _interrupted(d, server, scripted, monkeypatch, write_file("state/x.txt"))

    scripted(_checks_then_finishes())
    _status, run_dir = run_routine(d, server, run_ts=TS, resume_from=TS)
    upto = transcript_events(run_dir)
    upto = upto[:upto.index(_unknowns(run_dir)[0]) + 1]      # the first leg plus the note
    count, kinds = grounding_from(upto)
    assert (count, kinds) == (0, set())
    assert seen_paths(upto) == []


def test_a_users_command_counts_on_a_resumed_leg_as_it_does_live():
    """Live it adds to the count a finish may rest on and to no kind the run may claim it did."""
    ran = {"type": "observation", "payload": {"kind": "write_file"}}
    command = {"type": "observation", "payload": {"kind": "util", "user_command": True}}
    assert grounding_from([ran, command]) == (2, {"write_file"})
