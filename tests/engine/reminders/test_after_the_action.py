"""Reminders that watch what already happened (an observation, what the model said, a turn's
moment): each informs on the turn's observation, counts one fire, and never holds the action."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from helpers import prompt_text, reminder
from reminder_builders import reminder_holds, run_with_reminders
from rsched.engine.reminders import layer
from rsched.hooks.model import TURN_MOMENTS
from rsched.readmodels import gatereplay
from rsched.reminders import store
from scripted_endpoint import finish, util, write_file


def _loop(turn: int, *, user_reply: bool = False) -> SimpleNamespace:
    """The three loop fields `turn_moments` reads."""
    return SimpleNamespace(ctx=SimpleNamespace(turn=turn, user_replies=1 if user_reply else 0),
                           reminders=layer.ReminderState())


@pytest.mark.parametrize(("kind", "regex"), [
    ("result", r"wrote \d+ bytes to state/probe"),
    ("prose", "force.push"),
    ("turn:first", "^turn:first")])
def test_a_caution_about_what_happened_rides_the_observation_and_holds_nothing(
        make_routine, scripted, kind, regex):
    """The action runs, since its result, its prose and its turn are only known once it did, and
    the caution reaches the model on that same observation as one fire."""
    replies = [write_file("state/probe.txt", content="one", say="I will force push after this"),
               finish()]
    d, ep, events = run_with_reminders(
        make_routine, scripted, replies,
        local=[reminder("rem-w", regex, "the sibling reads that", kind=kind)])
    assert reminder_holds(events) == []
    assert (d / "state" / "probe.txt").read_text(encoding="utf-8") == "one"
    assert prompt_text(ep).count("the sibling reads that") == 1
    assert store.load_local(d)[0][0].stats["fires"] == 1


def test_a_result_reminder_does_not_match_the_action_that_produced_it(make_routine, scripted):
    """The action's rendering and its observation are different subjects, and a pattern written
    for one stays silent on the other."""
    d, _ep, events = run_with_reminders(
        make_routine, scripted, [util("danger"), write_file("state/x.txt"), finish()],
        local=[reminder("rem-r", "^util:danger", kind="result")])
    assert reminder_holds(events) == []
    assert store.load_local(d)[0][0].stats["fires"] == 0


def test_a_turn_first_reminder_fires_on_the_opening_observation_and_no_later_one(
        make_routine, scripted):
    """The moment is a property of the turn, so it never comes again however many turns follow."""
    replies = [write_file("state/one.txt"), write_file("state/two.txt"), finish()]
    d, ep, _events = run_with_reminders(
        make_routine, scripted, replies,
        local=[reminder("rem-first", "^turn:first", "it sets the direction", kind="turn:first")])
    shown = prompt_text(ep)
    assert shown.count("[REMINDER rem-first") == 1
    assert "on this turn's first turn]" in shown
    assert shown.index("[REMINDER rem-first") < shown.index("state/two.txt")
    assert store.load_local(d)[0][0].stats["fires"] == 1


def test_the_engine_and_the_replay_read_the_same_moments_from_the_same_turn():
    """Two implementations decide which moments a turn was: the engine's, which fires them,
    and the replay's, which re-derives them for a curator. A case either answers alone is
    drift."""
    ask = {"kind": "ask_user", "question": "which?"}
    plain = {"kind": "util", "name": "x"}
    ok = {"kind": "util", "name": "x", "exit": 0}
    bad = {"kind": "util", "name": "x", "exit": 2}
    cases = [(1, plain, ok, False), (4, plain, ok, False), (4, ask, ok, False),
             (4, plain, bad, False), (4, plain, ok, True), (1, ask, bad, True)]

    for index, action, obs, reply in cases:
        engine_said = layer.turn_moments(_loop(index, user_reply=reply), action, obs)
        replayed = gatereplay.moments(gatereplay.Turn(index=index, action=action,
                                                      observation=obs, user_reply=reply))
        assert engine_said == replayed, (index, action, obs, reply)
        assert set(engine_said) <= set(TURN_MOMENTS)


def test_the_answer_moment_fires_once_per_reply_rather_than_once_per_turn():
    """`answer` is the arrival of a reply, so it fires on the turn the count moves and stays
    silent until another one lands."""
    loop = _loop(4, user_reply=True)
    plain = {"kind": "util", "name": "x"}
    ok = {"kind": "util", "name": "x", "exit": 0}

    first = layer.turn_moments(loop, plain, ok)
    again = layer.turn_moments(loop, plain, ok)
    loop.ctx.user_replies = 2
    third = layer.turn_moments(loop, plain, ok)

    assert first == ["answer"] and again == [] and third == ["answer"]
