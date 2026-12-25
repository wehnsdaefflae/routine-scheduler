"""The finish gate's ladder, declared and asked through the hook-point registry (D152 step 6)."""

from __future__ import annotations

import dataclasses
import inspect
from types import SimpleNamespace

from rsched.engine.assists import dispatch, points
from rsched.engine.finish import gate, rungs
from rsched.measures import frictions


def _loop(*, reserved: bool = False):
    return SimpleNamespace(_finish_reserved=reserved)


def _ctx(*, depth: int = 0):
    return SimpleNamespace(depth=depth)


def test_the_registry_names_the_guard_mechanism_at_pre_finalize():
    """The gate's ladder is the mechanism that fires MOST at `pre-finalize` and the table named
    only the two authored faces riding it. A `fires` list that omits a live mechanism is the
    same defect routing the reminder layer through this table exposed in step 4.
    """
    assert "guard" in points.MECHANISMS
    point = points.point(rungs.POINT)
    assert point is not None
    assert rungs.MECHANISM in point.fires
    assert "engine/finish/rungs.py" in point.site       # the seam, not a guess
    assert dispatch.live(rungs.POINT) is True


def test_every_rung_delivers_a_payload_the_point_can_carry():
    """`pre-finalize`'s carrier is a held turn, but what reaches the model is PROSE it reads —
    so a rung's payload is `remind`, not the `hold` that PREVENTS an action at `pre-action`.
    `points.allows` refuses the mix in both directions, which is why a rung declaring the wrong
    one would be dropped by the table rather than silently never fire.
    """
    for rung in rungs.RUNGS:
        assert rung.payload in points.PAYLOADS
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


def test_the_table_lists_exactly_the_rungs_the_gate_asks(monkeypatch):
    """The pin that keeps the declaration honest: the gate asks every rung the table declares,
    under that name, and no question that is not in the table — the ladder IS the table, so
    adding a rung is one row and cannot become a guard on a policy nobody declared.
    """
    outcome, asked, events = _walk(monkeypatch)
    assert outcome == "stood" and events == []
    assert set(asked) == set(rungs.RUNG_KEYS)
    assert all(callable(r.ask) for r in rungs.RUNGS)
    # 12 since the browser-tab rung joined `recipe_verdict` (D200) and `checks_failed` (D265):
    # a finish that leaves a tab open in the one browser the whole fleet shares is handed back
    # once, because nothing closes it afterwards
    assert len(rungs.RUNG_KEYS) == len(rungs.RUNGS) == 12


def test_the_first_rung_that_objects_sets_the_finish_aside_and_ends_the_walk(monkeypatch):
    """Each rung is its own teaching deferral, never merged: the first objection is the one
    message the run reads, recorded under that rung's key, and no later rung is asked.
    """
    outcome, asked, events = _walk(monkeypatch, objecting="accounting")
    assert outcome is None
    assert asked == list(rungs.RUNG_KEYS[:rungs.RUNG_KEYS.index("accounting") + 1])
    assert events == [{"kind": "finish", "rejected": True, "accounting": True,
                       "message": "set aside"}]


def test_the_gate_keeps_no_hand_written_copy_of_the_access_policy():
    """The duplication the declaration removes: a copy of `ctx.depth == 0 and not
    loop._finish_reserved` per rung, where a copy that dropped the reserved half would lose a
    budget-exhausted run its authored summary, invisibly. The policy is read in ONE place; one
    more `_finish_reserved` read is LEFT on purpose: the unbacked-claim rung is ASKED on the
    reserved turn and records an error event instead of deferring, so that branch is a
    disposal, not an eligibility test.
    """
    source = inspect.getsource(rungs) + inspect.getsource(gate)
    assert source.count("_finish_reserved") == 2
    assert "_finish_reserved" in inspect.getsource(rungs._policy_ok)
    assert "_finish_reserved" in inspect.getsource(rungs._unbacked_claims)
    assert "ctx.depth == 0 and not loop._finish_reserved" not in source
    walker = inspect.getsource(gate.check_finish)
    assert "depth" not in walker and "_finish_reserved" not in walker


def test_a_child_is_asked_only_the_rung_declared_for_it():
    """A child run owes no accounting, no goals and no summary claims — but it CAN hold jobs,
    and one action settles that rung, so it is the single rung declared for any depth. That
    asymmetry was readable before only by noticing which `if` the jobs check sat outside of.
    """
    child = _ctx(depth=1)
    assert rungs.eligible(_loop(), child, "jobs_owed") is True
    for key in rungs.RUNG_KEYS:
        if key != "jobs_owed":
            assert rungs.eligible(_loop(), child, key) is False


def test_the_reserved_finish_turn_keeps_the_two_rungs_that_may_run_there():
    """Deferring the reserved turn force-finishes the run with an engine string and loses the
    summary the reserve exists to author — so every rung skips it EXCEPT the two whose
    declaration says otherwise: `jobs_owed` (one action settles it) and `unbacked_claims`
    (asked there, disposed of as an error event).
    """
    reserved = _loop(reserved=True)
    allowed = {k for k in rungs.RUNG_KEYS
               if rungs.eligible(reserved, _ctx(), k)}
    assert allowed == {"jobs_owed", "unbacked_claims"}


def test_an_undeclared_rung_is_not_asked_rather_than_asked_blindly():
    """Lenient like every reader in `hooks/`, and safe in this direction: an unknown key means
    the rung is not asked, so a stale caller degrades to the finish STANDING rather than to a
    guard firing on a policy nobody declared.
    """
    assert rungs.eligible(_loop(), _ctx(), "no_such_rung") is False
    assert rungs.eligible(_loop(), _ctx(), "") is False


def test_a_context_missing_its_attributes_disables_no_guard_silently():
    """`eligible` runs its predicate inside `dispatch.at`, where an exception means "did not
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


def test_the_declaration_names_the_rungs_in_the_order_check_finish_asks_them(monkeypatch):
    """A reader's list is only worth anything in the gate's own order — `frictions` picks the
    FIRST key a deferral carries, and the console names the rung from it.
    """
    _outcome, asked, _events = _walk(monkeypatch)
    assert asked == list(rungs.RUNG_KEYS)


def test_the_ladder_keeps_its_order():
    """The gate walks the table, so the table's order IS which objection a run reads first — and
    it is written out here because nothing else holds it. A user's message outranks everything;
    a reply declares itself final before it is asked to account; due jobs come before the
    accounting they feed; the free sensors come before the judge that costs a model call.
    """
    assert rungs.RUNG_KEYS == (
        "pending_user_input", "asked_back", "final_undeclared", "jobs_owed", "accounting",
        "recipe_verdict", "open_tabs", "assist", "no_actions", "unbacked_claims",
        "checks_failed", "claims_unsupported")


def test_a_rung_that_may_not_be_asked_of_this_finish_is_skipped_by_the_walk(monkeypatch):
    """The walk asks the declared policy before the question, so a child is put only the one
    rung declared for any depth.
    """
    child = SimpleNamespace(depth=1)
    _outcome, asked, _events = _walk(monkeypatch, ctx=child)
    assert asked == ["jobs_owed"]
