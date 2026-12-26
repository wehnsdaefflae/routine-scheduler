"""When a supervisor is sent for. The ladder is off until a routine enables it; a rung comes on
the interval since the last one, or earlier when an event pulls it forward, but never over a window
with no turn in it and never above the ladder's height. The knobs are read at every turn boundary,
so a malformed one takes its default instead of ending the run."""

from __future__ import annotations

import pytest

from ladder_fakes import LadderCtx, LadderLoop
from rsched.config.base import DEFAULT_LADDER, DEFAULT_TURN_INTERVAL
from rsched.engine.oversight import dispatch, ladder

SETTINGS = {"enabled": True, "turn_interval": 15, "rung_height": 3, "oversight_turns": 15}


def _loop(tmp_path, *, last_rung_turn=0, next_rung_in=0, pulled="", **ctx):
    """A worker at a turn boundary, `pulled` naming the event that was raised."""
    loop = LadderLoop(LadderCtx(tmp_path, **ctx), None)
    loop.ctx.last_rung_turn, loop.ctx.next_rung_in = last_rung_turn, next_rung_in
    loop.ctx.escalation_requested = pulled == "worker_requested"
    loop.ctx.outcome_claimed_met = pulled == "outcome_claimed_met"
    loop.repeat_failure_signal = ["util:x failed twice"] if pulled == "repeat_failure" else []
    return loop


# --- the knobs -----------------------------------------------------------------------------

@pytest.mark.parametrize("attrs", [{}, {"ladder": "yes please", "tuning": ["not", "a", "map"]}],
                         ids=["never heard of it", "malformed"])
def test_the_ladder_is_off_until_a_routine_enables_it(tmp_path, attrs):
    """The defaults are the config layer's own, so the routine page and the trigger show one
    number."""
    settings = ladder.ladder_settings(LadderCtx(tmp_path, **attrs))
    assert settings == {
        "enabled": False, "turn_interval": DEFAULT_TURN_INTERVAL,
        "rung_height": DEFAULT_LADDER["rung_height"],
        "oversight_turns": ladder.oversight_turns_for(DEFAULT_TURN_INTERVAL)}
    assert DEFAULT_LADDER["enabled"] is False


@pytest.mark.parametrize("bad", [0, -5, True, "15", 2.5, None])
def test_a_nonsense_turn_interval_falls_back(tmp_path, bad):
    ctx = LadderCtx(tmp_path, ladder={"enabled": True}, tuning={"ladder_turn_interval": bad})
    assert ladder.ladder_settings(ctx)["turn_interval"] == DEFAULT_TURN_INTERVAL


@pytest.mark.parametrize(("interval", "turns"),
                         [(2, 4), (6, 4), (10, 6), (15, 8), (20, 11), (30, 16), (50, 26)])
def test_a_rung_s_turn_cap_is_half_the_interval_and_a_judgement(interval, turns):
    """It grows slower than the work it reads, and never under what a judgement needs: a rung with
    one turn spends it on the reading and answers nothing."""
    assert ladder.oversight_turns_for(interval) == turns


@pytest.mark.parametrize(("override", "turns"), [
    ({}, 16), ({"oversight_turns": 25}, 25), ({"oversight_turns": 1}, ladder.MIN_OVERSIGHT_TURNS),
], ids=["derived", "tuned", "tuned too low"])
def test_tuning_may_set_the_cap_but_not_under_the_floor(tmp_path, override, turns):
    ctx = LadderCtx(tmp_path, ladder={"enabled": True},
                    tuning={"ladder_turn_interval": 30, **override})
    assert ladder.ladder_settings(ctx)["oversight_turns"] == turns


# --- the interval --------------------------------------------------------------------------

@pytest.mark.parametrize(("turn", "last", "next_in", "due"), [
    (14, 0, 0, None), (15, 0, 0, "interval"),
    (20, 15, 0, None), (30, 15, 0, "interval"),
    (19, 15, 5, None), (20, 15, 5, "interval"),
], ids=["before it", "on it", "counted from the last rung", "a whole one later",
        "a shortened one, before it", "a shortened one, on it"])
def test_a_rung_comes_on_the_interval_since_the_last_one(tmp_path, turn, last, next_in, due):
    """Counted from the run's start, every boundary past the first rung would be due."""
    loop = _loop(tmp_path, turn=turn, last_rung_turn=last, next_rung_in=next_in)
    assert ladder.rung_is_due(loop, SETTINGS) == due


# --- pulled forward ------------------------------------------------------------------------

@pytest.mark.parametrize("event", ["repeat_failure", "outcome_claimed_met", "worker_requested"])
@pytest.mark.parametrize("last", [0, 40], ids=["at the start", "right after a rung"])
def test_an_event_waits_for_a_window_with_a_turn_in_it(tmp_path, event, last):
    """The interval is a ceiling and no metronome, but over no turns there is nothing to judge.
    The event stays raised, so it is answered one turn later and not swallowed (R2958)."""
    loop = _loop(tmp_path, turn=last, last_rung_turn=last, pulled=event)
    assert ladder.rung_is_due(loop, SETTINGS) is None
    loop.ctx.turn += 1
    assert ladder.rung_is_due(loop, SETTINGS) == event


def test_one_turn_makes_a_window():
    """A thin window is still a dispatch: turns with nothing to show for them ARE the signal."""
    assert [dispatch.worth_a_rung(width) for width in (0, 1, 40)] == [False, True, True]


# --- never ---------------------------------------------------------------------------------

@pytest.mark.parametrize("pulled", ["", "worker_requested"], ids=["the interval", "an event"])
@pytest.mark.parametrize(("settings", "depth"), [
    ({"enabled": False}, 0), ({"rung_height": 1}, 1), ({}, 2),
], ids=["disabled", "at the ladder's height", "at the child-run depth limit"])
def test_no_rung_comes_when_disabled_or_from_the_top(tmp_path, settings, depth, pulled):
    """The top rung answers to a person, whatever was raised."""
    loop = _loop(tmp_path, turn=999, depth=depth, pulled=pulled)
    assert ladder.rung_is_due(loop, SETTINGS | settings) is None
