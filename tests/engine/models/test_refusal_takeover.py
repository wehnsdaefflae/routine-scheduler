"""A refused TURN is handed whole to the routine's uncensored model, whose reply is the turn's
action. Every refusal in a row doubles the window that model serves, up to a cap; then the
regular model is asked again, and a turn it completes ends the episode. With no model to take
over, or when that model refuses too, the ordinary recovery runs and the run fails honestly."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from loop_endpoints import (
    CLASSIFIER_REFUSAL,
    REFUSAL,
    VERDICT_YES,
    FakeEndpoint,
    FakeRegistry,
    fake_loop,
    refusal_events,
)
from rsched.config import ModelRef
from rsched.endpoints.base import EndpointError
from rsched.engine.models import refusal
from rsched.engine.models.completion import next_action
from scripted_endpoint import finish

#: The window each refusal in a row opens: doubled, then held at the cap.
WINDOWS = [(1, 1), (2, 2), (3, 4), (4, 8), (5, 16), (6, 16), (7, 16)]


def _rig(make_routine, main, unc=None, *, name: str, tool=None):
    """`(loop, main endpoint, uncensored endpoint)`; `name` keeps the cooldowns apart."""
    main_ep = FakeEndpoint(main)
    unc_ep = FakeEndpoint(unc) if unc is not None else None
    registry = FakeRegistry(main_ep, unc_ep, FakeEndpoint(tool) if tool else main_ep,
                            main_name=name)
    return fake_loop(make_routine, registry), main_ep, unc_ep


@pytest.mark.parametrize(("reply", "tool"), [
    (REFUSAL, [VERDICT_YES]), (CLASSIFIER_REFUSAL, None)], ids=["in prose", "a classifier stop"])
def test_a_refused_turn_is_taken_over_whole(make_routine, reply, tool):
    """The whole context goes over, not an excerpt; the refusing model is not asked again; and the
    refusal is flagged once."""
    loop, main, unc = _rig(make_routine, [reply], [finish(summary="served by the other model")],
                           name="whole", tool=tool)
    action, _ = next_action(loop)
    assert action["kind"] == "finish"
    assert unc.prompts == ["kickoff"] and main.calls == 1
    [flag] = [e["payload"] for e in refusal_events(loop)]
    assert (flag["where"], flag["takeover"], flag["takeover_model"]) == \
        ("loop", True, "uncensored-model")
    assert (flag["level"], flag["window"], loop.ctx.referrals) == (1, 1, 1)


@pytest.mark.parametrize(("level", "window"), WINDOWS)
def test_each_refusal_in_a_row_doubles_the_window(make_routine, level, window):
    """The refused turn is the window's first, so one less is left after it."""
    loop, _main, _unc = _rig(make_routine, [CLASSIFIER_REFUSAL], [finish()], name=f"bo{level}")
    loop.ctx.refusal_level = level - 1
    next_action(loop)
    assert (loop.ctx.refusal_level, loop.ctx.takeover_left) == (level, window - 1)
    assert refusal_events(loop)[0]["payload"]["window"] == window


def test_an_open_window_serves_the_next_turns_and_then_hands_back(make_routine):
    """Each served turn is spent from the window and counted; the regular model answers the turn
    after the last."""
    loop, main, unc = _rig(make_routine, [finish(summary="regular again")], [finish()],
                           name="window")
    loop.ctx.refusal_level, loop.ctx.takeover_left = 3, 2
    next_action(loop)
    next_action(loop)
    assert (unc.calls, main.calls, loop.ctx.takeover_left, loop.ctx.referrals) == (2, 0, 0, 2)
    assert loop.ctx.refusal_level == 3, "a turn the takeover served must not end the episode"
    next_action(loop)
    assert (unc.calls, main.calls) == (2, 1)
    assert loop.ctx.refusal_level == 0, "the regular model proved that it can serve"


def test_a_window_whose_model_no_longer_resolves_is_closed(make_routine):
    """The regular model serves at once, instead of every turn of the window asking again."""
    loop, main, _unc = _rig(make_routine, [finish()], name="gone")
    loop.ctx.takeover_left = 2
    next_action(loop)
    assert (main.calls, loop.ctx.takeover_left) == (1, 0)


def test_with_no_uncensored_model_the_run_fails_naming_the_refusal(make_routine):
    """The chain is walked as for any failure, and a chain of one ends there."""
    loop, _main, _unc = _rig(make_routine, [CLASSIFIER_REFUSAL], name="none")
    with pytest.raises(EndpointError, match="no usable fallback model"):
        next_action(loop)
    [flag] = [e["payload"] for e in refusal_events(loop)]
    assert flag["takeover"] is False
    assert "no uncensored model configured" in flag["takeover_error"]
    assert loop.ctx.refusal_level == 0, "nothing took over, so no episode began"


def test_the_uncensored_model_refusing_is_a_dead_end(make_routine):
    """Its chain is its own: the turn neither climbs a rung nor bounces back to the model that
    refused first."""
    loop, main, unc = _rig(make_routine, [CLASSIFIER_REFUSAL], [CLASSIFIER_REFUSAL], name="dead")
    with pytest.raises(EndpointError):
        next_action(loop)
    assert (main.calls, unc.calls) == (1, 1)
    first, *rest = [e["payload"] for e in refusal_events(loop)]
    assert first["takeover"] is True and not any(p["takeover"] for p in rest)
    assert loop.ctx.refusal_level == 1


@pytest.mark.parametrize(("broken", "refusing", "why"), [
    (False, ("unc-ep", "unc-model"), ("note", "dead end")),
    (True, ("main-ep", "main-model"), ("takeover_error", "left the catalog")),
], ids=["it is the model that refused", "it no longer resolves"])
def test_a_takeover_that_cannot_happen_is_recorded_with_its_reason(
        make_routine, broken, refusing, why):
    """The record says why the refused turn stayed where it was, and no episode begins."""
    loop, _main, _unc = _rig(make_routine, [REFUSAL], [finish()], name="cannot")
    if broken:
        def for_uncensored(_models, _efforts):
            raise EndpointError("catalog entry left the catalog")
        loop.ctx.registry = SimpleNamespace(for_uncensored=for_uncensored)
    record, target = refusal.engage_takeover(loop.ctx, refusal=REFUSAL.text, where="loop",
                                             model="main-model", refusing=refusing)
    assert target is None and record["takeover"] is False
    assert why[1] in record[why[0]]
    assert loop.ctx.refusal_level == 0


def test_the_model_that_takes_over_is_the_one_the_routine_names(make_routine):
    """The target comes back resolved, ready to serve."""
    loop, _main, unc = _rig(make_routine, [REFUSAL], [finish()], name="named")
    _record, target = refusal.engage_takeover(loop.ctx, refusal=REFUSAL.text, where="loop")
    assert target == (unc, ModelRef("unc-ep", "unc-model", name="uncensored-model"))
