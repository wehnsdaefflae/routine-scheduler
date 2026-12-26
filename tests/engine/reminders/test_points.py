"""The reminder layer asks the hook-point registry where each of its kinds is tested and what it
may do there, and matches each kind only against its own subject."""

from __future__ import annotations

from types import SimpleNamespace

from helpers import reminder
from rsched.engine.assists import points
from rsched.engine.reminders import layer
from rsched.reminders import store


def _loop(*rems: store.Reminder) -> SimpleNamespace:
    return SimpleNamespace(reminders=layer.ReminderState(live=list(rems)))


def test_every_trigger_kind_reaches_its_point_with_a_payload_the_point_allows():
    """A kind whose payload its point refuses is a reminder that can never fire."""
    for kind in store.KINDS:
        name = points.for_trigger(kind)
        assert name, f"{kind!r} maps to no point"
        payload = layer.payload_of(kind)
        assert points.allows(name, payload), (
            f"{kind!r} delivers {payload!r} at {name!r}, which does not allow it")


def test_only_the_holding_kind_delivers_a_hold():
    """`store.HOLDING_KINDS` is the authority; the layer derives its payload from it."""
    assert layer.payload_of("action") == "hold"
    for kind in store.KINDS:
        if kind != "action":
            assert layer.payload_of(kind) == "remind", kind
    assert layer.payload_of("nonsense") == "remind"


def test_the_first_turn_point_carries_a_reminder_on_the_observation():
    """A `turn:first` reminder is delivered on the first turn's observation tail, so the point
    it is placed on must name that carrier and allow a reminder, or none of them fires."""
    assert points.POINTS["run-start"].carrier == "observation_tail"
    assert points.allows("run-start", "remind") is True
    first = reminder("rem-1", "^turn:first", kind="turn:first")
    assert layer.matching_at(_loop(first), "turn:first", "turn:first\nthe observation") == [first]


def test_what_the_model_said_is_tested_with_the_turns_observation():
    """A turn's `say` is matched in the same pass as its observation: the point says when a
    hook is tested, the kind says what it watches."""
    assert points.for_trigger("prose") == points.for_trigger("result") == "post-action"
    assert "reminder" not in points.POINTS["turn-boundary"].fires


def test_a_reminder_of_another_kind_never_fires_at_this_point():
    """A pattern aimed at an action string says nothing about an observation, so the
    subjects are never crossed."""
    loop = _loop(reminder("rem-a", "util:x", kind="action"), reminder("rem-r", "util:x", kind="result"))
    assert [r.id for r in layer.matching_at(loop, "action", "util:x --json")] == ["rem-a"]
    assert [r.id for r in layer.matching_at(loop, "result", "util:x --json")] == ["rem-r"]


def test_a_pattern_that_raises_does_not_fire_and_does_not_fail_the_turn():
    """A reminder's pattern is written by a run and matched inside the turn loop, so one that
    raises counts as not firing and the others are still asked."""
    class Exploding(store.Reminder):
        def matches(self, target: str) -> bool:
            raise RuntimeError("pattern exploded")

    bad = Exploding(**reminder("rem-bad", "x", kind="result").as_record())
    good = reminder("rem-ok", "exit 1", kind="result")
    assert layer.matching_at(_loop(bad, good), "result", "exit 1") == [good]


def test_an_unmapped_kind_fires_nothing_rather_than_matching_anyway():
    """A direct match as a fallback would make the registry advisory."""
    loop = _loop(reminder("rem-1", ".*", kind="result"))
    assert layer.matching_at(loop, "no-such-kind", "anything") == []
    assert layer.matching_at(_loop(), "result", "anything") == []


def test_the_matching_ones_come_back_in_the_live_sets_order():
    """One line is rendered per reminder in the set's own order, so the dispatcher neither
    reorders nor returns one whose pattern does not match."""
    loop = _loop(*(reminder(rid, regex, kind="result") for rid, regex in (
        ("rem-1", "e"), ("rem-2", r"^exit 1\b"), ("rem-no", "nope"), ("rem-3", "i"))))
    assert [r.id for r in layer.matching_at(loop, "result", "exit 1 — failed")] == [
        "rem-1", "rem-2", "rem-3"]
