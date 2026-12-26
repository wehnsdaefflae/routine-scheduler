"""The hook points: every moment a hook can fire at, what a hook there may do, and the evaluator.
A rule's moments and a reminder's trigger kinds are both placed on this one table, so the two
layers cannot disagree about what a moment carries. Only a point whose carrier is a held turn can
change what runs."""

from __future__ import annotations

import ast
import re
from typing import get_args

import pytest

from rsched.engine.assists import points
from rsched.engine.assists.predicates import PREDICATES
from rsched.library import assists
from rsched.reminders import store
from tree_index import SRC

#: A point's `site`: a source file, and usually the function in it that fires the point.
_SITE = re.compile(r"([a-z_/]+\.py)(?:::(\w+))?")


def test_every_assist_moment_is_a_point_and_carries_the_same_payloads():
    """A disagreement about what a moment may carry would make the table a second opinion
    and not the one vocabulary."""
    for moment, payloads in assists.MOMENT_PAYLOADS.items():
        name = points.for_moment(moment)
        assert name, f"assist moment {moment!r} maps to no hook point"
        assert name in points.POINTS
        for payload in payloads:
            assert points.allows(name, payload), (
                f"{moment!r} may carry {payload!r} but point {name!r} does not allow it")


def test_every_reminder_trigger_kind_is_a_point():
    """A trigger kind with no point would be one the registry cannot place, so nothing would
    test it."""
    for kind in store.KINDS:
        name = points.for_trigger(kind)
        assert name, f"reminder trigger kind {kind!r} maps to no hook point"
        assert name in points.POINTS


def test_exactly_two_points_can_change_what_runs():
    """`pre-action` prevents an action and `pre-finalize` defers a finish; every other point rides
    a carrier that costs nothing."""
    assert points.HOLDING_POINTS == ("pre-action", "pre-finalize")


def test_a_point_that_can_perform_an_action_is_one_that_cannot_change_what_runs():
    """A performed action reports and never vetoes, so it is offered exactly where nothing is
    held."""
    assert set(points.ACTION_POINTS) == set(points.POINTS) - set(points.HOLDING_POINTS)


def test_a_free_point_cannot_hold_and_the_held_point_cannot_merely_remind():
    """At `pre-action` the action has been emitted, so the only way to reach the model is to
    stop it; at a free point there is no action to stop."""
    assert points.allows("pre-action", "hold") is True
    assert points.allows("pre-action", "remind") is False
    assert points.allows("post-action", "remind") is True
    assert points.allows("post-action", "hold") is False


@pytest.mark.parametrize("name", points.POINTS)
def test_every_point_names_who_fires_there_and_a_seam_that_exists(name):
    """The table is read as fact, so a row cannot be a moment nothing reaches: each names a
    mechanism, a carrier and a payload from the vocabulary, and a site that is a real file and, where
    it says so, a real function in it."""
    point = points.POINTS[name]
    assert point.fires and set(point.fires) <= set(get_args(points.Mechanism))
    assert point.payloads and set(point.payloads) <= set(get_args(points.Payload))
    assert point.carrier in get_args(points.Carrier)
    sites = _SITE.findall(point.site)
    assert sites, point.site
    for path, function in sites:
        tree = ast.parse((SRC / path).read_text(encoding="utf-8"))
        names = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
        assert not function or function in names, (path, function)


@pytest.mark.parametrize(("moment", "seam"), [
    ("spawn", "announce_started_children"),       # `spawn` is the stored name of the moment
    ("child-exit", "announce_finished_children"),
    ("run-end", "finish_run"),
    ("restart", "at_daemon_exit"),
])
def test_a_moment_with_no_action_in_hand_is_fired_by_a_rule_and_cannot_hold(moment, seam):
    """These four are reached by a rule alone, from one named seam. The coupling is enforced where
    a rule is written too: the linter refuses a hold there."""
    point = points.POINTS[points.for_moment(moment)]
    assert point.fires == ("rule",) and seam in point.site
    [payload] = assists.MOMENT_PAYLOADS[moment]
    assert points.allows(moment, payload) and not points.allows(moment, "hold")
    [predicate] = [p for p, m in assists.PREDICATE_MOMENTS.items() if m == moment]
    got, problems = assists.normalize_assists(
        [{"id": "x", "moment": moment, "predicate": predicate, "payload": "hold", "line": "no"}],
        rule="r")
    assert got == [] and moment in problems[0] and "hold" in problems[0]


def test_a_payload_the_engine_cannot_honour_is_not_in_the_vocabulary():
    """`run`, executing something at a point, is not built: a value the engine cannot honour
    would be a lie in its own registry."""
    assert "run" not in get_args(points.Payload)
    assert set(get_args(points.Payload)) >= set(assists.PAYLOADS)


def test_firing_returns_the_candidates_that_fire_in_order():
    """What fires is the caller's own decision, and the order is the caller's too."""
    fired = points.firing("post-action", ["a", "b", "c"], lambda c: c != "b",
                          payload=lambda _c: "remind")
    assert fired == ["a", "c"]


def test_firing_drops_a_candidate_whose_payload_the_point_cannot_carry():
    """Offering the wrong payload is dropped by the table, not left to be a silent no-op at
    delivery."""
    fired = points.firing("pre-action", ["hold-one", "remind-one"], lambda _c: True,
                          payload=lambda c: c.split("-")[0])
    assert fired == ["hold-one"]


def test_a_predicate_that_raises_does_not_fire_and_does_not_fail_the_turn():
    """A hook layer live in every run must never be able to break one: the raising candidate
    is simply absent."""
    def boom(candidate):
        if candidate == "bad":
            raise RuntimeError("predicate exploded")
        return True

    assert points.firing("post-action", ["ok", "bad", "fine"], boom,
                         payload=lambda _c: "remind") == ["ok", "fine"]


def test_an_unknown_point_fires_nothing_rather_than_raising():
    """A stored hook from a newer build is inert, never fatal."""
    assert points.firing("no-such-point", ["a"], lambda _c: True,
                         payload=lambda _c: "remind") == []
    assert "no-such-point" not in points.HOLDING_POINTS
    assert points.allows("no-such-point", "remind") is False


def test_every_predicate_the_library_accepts_is_one_the_engine_answers_at_that_moment():
    """The library validates a declaration against its own table and the engine resolves it in
    another: a name in only one, or placed at two moments, is an assist that lints clean and never
    fires."""
    assert {name: p.moment for name, p in PREDICATES.items()} == assists.PREDICATE_MOMENTS
    assert set(assists.PREDICATE_MOMENTS.values()) == set(assists.MOMENTS)
    assert all(p.describes.strip() for p in PREDICATES.values())
