"""Production code does not defend itself against `RunContext` fields the dataclass DECLARES: a
`getattr(ctx, "server", None)` where the class says `server: ServerConfig` is a fallback for a
case only a test fixture could cause, so the fix is the fixture (`tests/support/ctx_builders.make_ctx`)
or a `KEPT` entry arguing its case. A guard on an attribute declared NOWHERE is not counted —
`getattr` is the only honest read of one — so production may attach none (F1063)."""

from __future__ import annotations

import ast
from collections.abc import Iterable

from double_survey import class_facts, collaborator_surface
from tree_index import SRC, Parsed, over

#: ~75% of what RunContext declares. Below this the surface is being read from the wrong class or
#: the `ast` pass broke, and every guard would read as legitimate.
MIN_DECLARED = 75

#: (module, field) → why that guard is FAIL-SAFE LOGIC rather than fixture defence, and stays.
#: An entry is a claim about the call site: the predicate runs somewhere an AttributeError would
#: be SWALLOWED into a wrong answer, so the explicit default is the behaviour.
KEPT: dict[tuple[str, str], str] = {
    ("src/rsched/engine/finish/rungs.py", "depth"):
        "`eligible` runs its predicate inside `points.firing`, where an exception means `did not "
        "fire` — a missing attribute would quietly switch a finish GUARD OFF rather than raise. "
        "The explicit default is the strict reading (depth 0), and "
        "tests/engine/finish/test_finish_rungs.py::test_a_context_missing_its_attributes_disables_no_guard_"
        "silently pins exactly that, with a bare SimpleNamespace() for both arguments.",
    ("src/rsched/engine/actions/utilspend.py", "add_usage"):
        "`run_and_book` takes `ctx: object`, runs for EVERY util call, and books spend as its "
        "last act — a hard attribute read turns an unbooked reading into an AttributeError that "
        "kills the util call itself. Its own docstring states the licence and bounds it to the "
        "RUN's shape, and "
        "tests/engine/actions/test_util_spend.py::test_a_context_stand_in_without_booking_still_runs_the_util "
        "pins it with a bare class.",
    ("src/rsched/engine/loop/control.py", "root_run_dir"):
        "The per-call cancel is also asked of the BACKGROUND proxy (engine/background."
        "_cancellable_ctx), a `__getattr__` delegate rather than a RunContext, and of contexts "
        "no loop drives — `no run dir` is a documented answer (never cancelled, as "
        "`_never_aborted` answers for the abort), pinned by tests/engine/background/test_background_actions.py::"
        "test_the_cancel_check_is_keyed_by_handle_not_by_the_turn_that_started_it with "
        "`root_run_dir = None` on both of its classes.",
    ("src/rsched/engine/loop/control.py", "turn"):
        "Read on the same line as `root_run_dir` and for the same caller: the background proxy "
        "and the loop-less contexts above. Splitting the pair would leave half a guard.",
    ("src/rsched/engine/loop/run_context.py", "job_dir"):
        "`work_dir` is a FREE FUNCTION precisely so a lighter context works too — its own "
        "docstring says so, engine/actions/writeform.py repeats it at the call site, and it is read "
        "on every path resolution in the engine. The job layer is optional, so `job_dir` is "
        "absent on contexts built without it.",
}


def declared_surface() -> frozenset[str]:
    """Everything `RunContext` DECLARES: annotated fields plus what the class assigns to itself.

    Not `double_survey.surface("ctx")`, which also folds in every `ctx.x = …` in `src/`: a double
    must be able to carry those, and here they are exactly what the class does NOT declare.
    """
    facts = class_facts("ctx")
    return facts.declared | facts.assigned


def guards_in(nodes: Iterable[ast.AST]) -> list[tuple[int, str]]:
    """Every `getattr(<a ctx>, "<a field>", …)` as (line, field). `ctx`, `self.ctx` and
    `loop.ctx` all count: what matters is the object, not the local name it arrived under.
    """
    found = []
    for node in nodes:
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "getattr" and len(node.args) >= 2):
            continue
        target, field = node.args[:2]
        is_ctx = ((isinstance(target, ast.Name) and target.id == "ctx")
                  or (isinstance(target, ast.Attribute) and target.attr == "ctx"))
        if is_ctx and isinstance(field, ast.Constant) and isinstance(field.value, str):
            found.append((node.lineno, field.value))
    return found


@over(SRC)
def _ctx_reads(file: Parsed) -> list[tuple[str, int, str]]:
    return [(file.rel, line, field) for line, field in guards_in(file.nodes)]


def _guards() -> list[tuple[str, int, str]]:
    """Every guard on a DECLARED field under `src/`, the `KEPT` ones included."""
    declared = declared_surface()
    return [hit for hits in _ctx_reads().values() for hit in hits if hit[2] in declared]


def test_production_does_not_guard_against_a_declared_run_context_field() -> None:
    found = [f"  {module}:{line}  getattr(ctx, {field!r}, …)" for module, line, field in _guards()
             if (module, field) not in KEPT]
    assert not found, (
        f"{len(found)} guard(s) against a DECLARED RunContext field. A field the dataclass "
        f"requires is always there: read it. If a test made you add the guard, give that test a "
        f"real context — `tests/support/ctx_builders.make_ctx(tmp_path, …)` — instead:\n"
        + "\n".join(found))


def test_every_exemption_still_names_a_real_guard() -> None:
    """An entry whose guard is gone still reads as an argument for keeping one."""
    present = {(module, field) for module, _line, field in _guards()}
    assert sorted(set(KEPT) - present) == [], "KEPT names guards that no longer exist: drop them"


def test_the_declared_surface_is_read_from_the_real_class() -> None:
    """An empty surface would make every guard look legitimate."""
    declared = declared_surface()
    assert len(declared) >= MIN_DECLARED
    assert {"server", "registry", "transcript", "routine", "budgets"} <= declared


def test_the_scan_sees_a_guard_and_which_field_it_is_on() -> None:
    """Fed the shape it exists for, on both ways a context arrives, and a plain read beside it."""
    source = """
def apply(ctx, position):
    server = getattr(ctx, "server", None)
    return server.name if server else getattr(self.ctx, "turn", 0) + ctx.depth + getattr(x, "y")
"""
    assert guards_in(ast.walk(ast.parse(source))) == [(3, "server"), (4, "turn")]


def test_everything_production_attaches_to_a_context_is_declared_on_it() -> None:
    """An attribute attached from outside drifts the declared shape away from the real one, where
    neither mypy nor a reader sees the whole of it, and makes the guards above look reasonable."""
    attached = collaborator_surface("ctx")
    assert len(attached) >= 20, "the scan went quiet, and a quiet scan reports a clean shape"
    undeclared = sorted(attached - declared_surface())
    assert undeclared == [], (
        "attached to RunContext at runtime and declared nowhere — declare each on the dataclass "
        "with its default, or move it into a declared state object the context holds")
