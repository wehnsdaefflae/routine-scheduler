"""The finish gate's ladder, declared and asked through the hook-point registry (D152 step 6)."""

from __future__ import annotations

import ast
import inspect
from pathlib import Path
from types import SimpleNamespace

from rsched.engine.assists import dispatch, points
from rsched.engine.finish import finish_rungs, finishgate, opentabs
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
    point = points.point(finish_rungs.POINT)
    assert point is not None
    assert finish_rungs.MECHANISM in point.fires
    assert "engine/finish/finish_rungs.py" in point.site       # the seam, not a guess
    assert dispatch.live(finish_rungs.POINT) is True


def test_every_rung_delivers_a_payload_the_point_can_carry():
    """`pre-finalize`'s carrier is a held turn, but what reaches the model is PROSE it reads —
    so a rung's payload is `remind`, not the `hold` that PREVENTS an action at `pre-action`.
    `points.allows` refuses the mix in both directions, which is why a rung declaring the wrong
    one would be dropped by the table rather than silently never fire.
    """
    for rung in finish_rungs.RUNGS:
        assert rung.payload in points.PAYLOADS
        assert points.allows(finish_rungs.POINT, rung.payload) is True
    assert points.allows(finish_rungs.POINT, "hold") is False


#: Modules the gate DELEGATES a rung to — a rung whose predicate and prose are too big for a
#: file already at the house bar. Their `eligible` calls are the gate asking, so the pin below
#: reads them too; a delegate that stopped asking would otherwise read as a rung nobody asks.
DELEGATES = (opentabs,)


def _asked_keys(module) -> set[str]:
    """Every rung key `module` asks `finish_rungs.eligible` for, by AST — the key written as a
    literal, or as a module-level constant naming one.
    """
    found: set[str] = set()
    for node in ast.walk(ast.parse(inspect.getsource(module))):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "eligible" and len(node.args) == 3):
            continue
        key = node.args[2]
        if isinstance(key, ast.Constant):
            found.add(str(key.value))
        elif isinstance(key, ast.Name):
            found.add(str(getattr(module, key.id)))
    return found


def test_the_table_lists_exactly_the_rungs_the_gate_asks():
    """The pin that keeps the declaration honest: every key the table declares is asked under
    that name by `finishgate` or by a module it delegates a rung to, and every `eligible(...)`
    call names a declared rung. Read off the source by AST, so adding a rung to one side alone
    reds here instead of becoming a guard on a policy nobody declared.
    """
    asked = _asked_keys(finishgate).union(*(_asked_keys(m) for m in DELEGATES))
    assert asked == set(finish_rungs.RUNG_KEYS)
    # 12 since the browser-tab rung joined `recipe_verdict` (D200) and `checks_failed` (D265):
    # a finish that leaves a tab open in the one browser the whole fleet shares is handed back
    # once, because nothing closes it afterwards
    assert len(finish_rungs.RUNG_KEYS) == len(finish_rungs.RUNGS) == 12


def test_the_gate_keeps_no_hand_written_copy_of_the_access_policy():
    """The duplication this step removes. Five copies of `ctx.depth == 0 and not
    loop._finish_reserved` stood in `check_finish`, each one a rung's access policy written out
    again; a copy that dropped the reserved half would lose a budget-exhausted run its authored
    summary, invisibly. One `_finish_reserved` read is LEFT on purpose: the unbacked-claim rung
    is ASKED on the reserved turn and records an error event instead of deferring, so that
    branch is a disposal, not an eligibility test.
    """
    source = inspect.getsource(finishgate)
    assert source.count("_finish_reserved") == 1
    assert "ctx.depth == 0 and not loop._finish_reserved" not in source


def test_a_child_is_asked_only_the_rung_declared_for_it():
    """A child run owes no accounting, no goals and no summary claims — but it CAN hold jobs,
    and one action settles that rung, so it is the single rung declared for any depth. That
    asymmetry was readable before only by noticing which `if` the jobs check sat outside of.
    """
    child = _ctx(depth=1)
    assert finish_rungs.eligible(_loop(), child, "jobs_owed") is True
    for key in finish_rungs.RUNG_KEYS:
        if key != "jobs_owed":
            assert finish_rungs.eligible(_loop(), child, key) is False


def test_the_reserved_finish_turn_keeps_the_two_rungs_that_may_run_there():
    """Deferring the reserved turn force-finishes the run with an engine string and loses the
    summary the reserve exists to author — so every rung skips it EXCEPT the two whose
    declaration says otherwise: `jobs_owed` (one action settles it) and `unbacked_claims`
    (asked there, disposed of as an error event).
    """
    reserved = _loop(reserved=True)
    allowed = {k for k in finish_rungs.RUNG_KEYS
               if finish_rungs.eligible(reserved, _ctx(), k)}
    assert allowed == {"jobs_owed", "unbacked_claims"}


def test_an_undeclared_rung_is_not_asked_rather_than_asked_blindly():
    """Lenient like every reader in `hooks/`, and safe in this direction: an unknown key means
    the rung is not asked, so a stale caller degrades to the finish STANDING rather than to a
    guard firing on a policy nobody declared.
    """
    assert finish_rungs.eligible(_loop(), _ctx(), "no_such_rung") is False
    assert finish_rungs.eligible(_loop(), _ctx(), "") is False


def test_a_context_missing_its_attributes_disables_no_guard_silently():
    """`eligible` runs its predicate inside `dispatch.at`, where an exception means "did not
    fire" — so a context without `depth` would quietly switch a guard OFF. The defaults are
    explicit for that reason, and they default to the STRICT reading (depth 0, not reserved).
    """
    assert finish_rungs.eligible(SimpleNamespace(), SimpleNamespace(), "accounting") is True


def test_the_friction_counter_reads_the_declaration_instead_of_a_copy():
    """A deferral falls into the `no_action` bucket unless the counter knows its rung, so the
    counter keeps no ladder of its own: it is HANDED the declaration, which is
    what makes a new rung counted the day it is declared.
    """
    deferral = {"type": "observation", "payload": {"kind": "finish", "rejected": True,
                                                   "pending_user_input": True}}
    assert not hasattr(frictions, "RUNGS")
    assert frictions.from_events([deferral], finish_rungs.RUNG_KEYS) == {
        "deferral:pending_user_input": 1}
    assert frictions.from_events([deferral], ()) == {"deferral:no_action": 1}


def test_the_declaration_names_the_rungs_in_the_order_check_finish_asks_them():
    """A reader's list is only worth anything in the gate's own order — `frictions` picks the
    FIRST key a deferral carries, and the console names the rung from it.
    """
    body = next(n for n in ast.walk(ast.parse(inspect.getsource(finishgate)))
                if isinstance(n, ast.FunctionDef) and n.name == "check_finish")
    direct = [node.args[2].value for node in ast.walk(body)
              if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
              and node.func.attr == "eligible" and len(node.args) == 3
              and isinstance(node.args[2], ast.Constant)]
    via_helper = ["final_undeclared", "jobs_owed", "accounting", "recipe_verdict",
                  *(k for m in DELEGATES for k in _asked_keys(m))]
    assert set(direct) | set(via_helper) == set(finish_rungs.RUNG_KEYS)
    assert direct == [k for k in finish_rungs.RUNG_KEYS if k not in via_helper]


def test_the_module_lives_outside_the_gate_because_the_gate_is_at_the_size_bar():
    """Not decoration: `engine/finish/finishgate.py` is within ~15 lines of the house's 350-line bar,
    which is why the table is its own module — the same reason `engine/reminders/remind_points.py` is not
    six lines inside `engine/reminders/remind.py`.
    """
    gate = Path(inspect.getsourcefile(finishgate))
    assert len(gate.read_text(encoding="utf-8").splitlines()) <= 350
    table = Path(inspect.getsourcefile(finish_rungs))
    assert len(table.read_text(encoding="utf-8").splitlines()) <= 350
