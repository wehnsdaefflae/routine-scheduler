"""The finish gate's ladder: which guards are asked of a finish, of whose finish, in what order, and
what the first objection does. The declaration is one table that the gate walks, the hook-point
registry names and the friction counter reads."""

from __future__ import annotations

import dataclasses
from types import SimpleNamespace
from typing import get_args

import pytest

from rsched.engine.assists import points
from rsched.engine.finish import gate, rungs
from rsched.measures import frictions


def _loop(*, reserved: bool = False):
    return SimpleNamespace(_finish_reserved=reserved)


def _ctx(*, depth: int = 0):
    return SimpleNamespace(depth=depth)


def test_the_registry_names_the_guard_mechanism_at_pre_finalize():
    """The ladder is the mechanism that fires MOST there; a `fires` list that omits a live
    mechanism misinforms everything that reads the table."""
    assert "guard" in get_args(points.Mechanism)
    point = points.POINTS[rungs.POINT]
    assert rungs.MECHANISM in point.fires
    assert "engine/finish/rungs.py" in point.site       # the seam, not a guess


def test_every_rung_delivers_a_payload_the_point_can_carry():
    """`pre-finalize`'s carrier is a held turn, but what reaches the model is PROSE it reads —
    so a rung's payload is `remind`, not the `hold` that PREVENTS an action at `pre-action`.
    `points.allows` refuses the mix in both directions, which is why a rung declaring the wrong
    one would be dropped by the table rather than silently never fire.
    """
    for rung in rungs.RUNGS:
        assert rung.payload in get_args(points.Payload)
        assert points.allows(rungs.POINT, rung.payload) is True
    assert points.allows(rungs.POINT, "hold") is False


def _walk(monkeypatch, *, objecting: str = "", loop=None, ctx=None):
    """Run `check_finish` over the declared ladder with every rung's question replaced by a
    spy: `(what it returned, the keys asked in order, the deferral observations recorded)`.
    """
    asked: list[str] = []
    events: list[dict] = []

    def spy(rung):
        def ask(_finish):
            asked.append(rung.key)
            return ("set aside", {rung.key: True}) if rung.key == objecting else None
        return dataclasses.replace(rung, ask=ask, after=None)

    monkeypatch.setattr(rungs, "RUNGS", tuple(spy(r) for r in rungs.RUNGS))
    monkeypatch.setattr(gate, "_stand", lambda _finish: "stood")
    loop = loop or SimpleNamespace(_finish_reserved=False, messages=[])
    ctx = ctx or SimpleNamespace(
        depth=0, turn=1, write_status=lambda *a, **k: None,
        transcript=SimpleNamespace(event=lambda _type, payload, **_kw: events.append(payload)))
    return gate.check_finish(loop, {"kind": "finish"}, ctx), asked, events


def test_the_first_rung_that_objects_sets_the_finish_aside_and_ends_the_walk(monkeypatch):
    """Each rung is its own teaching deferral, never merged: the first objection is the one
    message the run reads, recorded under that rung's key, and no later rung is asked.
    """
    outcome, asked, events = _walk(monkeypatch, objecting="accounting")
    assert outcome is None
    assert asked == list(rungs.RUNG_KEYS[:rungs.RUNG_KEYS.index("accounting") + 1])
    assert events == [{"kind": "finish", "rejected": True, "accounting": True,
                       "message": "set aside"}]


def test_an_undeclared_rung_is_not_asked_rather_than_asked_blindly():
    """Lenient like every reader in `hooks/`, and safe in this direction: an unknown key means
    the rung is not asked, so a stale caller degrades to the finish STANDING rather than to a
    guard firing on a policy nobody declared.
    """
    assert rungs.eligible(_loop(), _ctx(), "no_such_rung") is False
    assert rungs.eligible(_loop(), _ctx(), "") is False


def test_a_context_missing_its_attributes_disables_no_guard_silently():
    """`eligible` runs its predicate inside `points.firing`, where an exception means "did not
    fire" — so a context without `depth` would quietly switch a guard OFF. The defaults are
    explicit for that reason, and they default to the STRICT reading (depth 0, not reserved).
    """
    assert rungs.eligible(SimpleNamespace(), SimpleNamespace(), "accounting") is True


def test_the_friction_counter_reads_the_declaration_instead_of_a_copy():
    """A deferral falls into the `no_action` bucket unless the counter knows its rung, so the
    counter keeps no ladder of its own: it is HANDED the declaration, which is
    what makes a new rung counted the day it is declared.
    """
    deferral = {"type": "observation", "payload": {"kind": "finish", "rejected": True,
                                                   "pending_user_input": True}}
    assert not hasattr(frictions, "RUNGS")
    assert frictions.from_events([deferral], rungs.RUNG_KEYS) == {
        "deferral:pending_user_input": 1}
    assert frictions.from_events([deferral], ()) == {"deferral:no_action": 1}


def test_the_gate_asks_every_declared_rung_in_the_order_written_here(monkeypatch):
    """The gate walks the table, so the table's order IS which objection a run reads first — and
    it is written out because nothing else holds it. A user's message outranks everything; a reply
    declares itself final before it is asked to account; due jobs come before the accounting they
    feed; the free sensors come before the judge that costs a model call.
    """
    outcome, asked, events = _walk(monkeypatch)
    assert outcome == "stood" and events == []
    assert asked == list(rungs.RUNG_KEYS) == [
        "pending_user_input", "asked_back", "final_undeclared", "jobs_owed", "accounting",
        "recipe_verdict", "open_tabs", "assist", "no_actions", "unbacked_claims",
        "checks_failed", "claims_unsupported"]


@pytest.mark.parametrize(("loop", "ctx", "allowed"), [
    pytest.param({}, {"depth": 1}, ["jobs_owed"], id="a-child"),
    pytest.param({"_finish_reserved": True}, {"depth": 0}, ["jobs_owed", "unbacked_claims"],
                 id="the-reserved-turn"),
])
def test_the_walk_puts_only_the_rungs_that_may_be_asked_of_this_finish(monkeypatch, loop, ctx,
                                                                       allowed):
    """A child owes no accounting, goals or summary claims, but it CAN hold jobs. Deferring the
    reserved turn would force-finish the run and lose the summary the reserve exists to author, so
    it keeps the rung one action settles and the one that records an error instead of deferring."""
    _outcome, asked, _events = _walk(
        monkeypatch, loop=SimpleNamespace(**{"_finish_reserved": False, "messages": []} | loop),
        ctx=SimpleNamespace(**ctx))
    assert asked == allowed
