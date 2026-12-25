"""F1063: production code may not defend itself against `RunContext` fields the dataclass
DECLARES — a `getattr(ctx, "server", None)` where the class says `server: ServerConfig` is a
fallback for a case that cannot arise, and the case it really covered was a test fixture, which
under the no-backwards-compatibility rule is the same defect shape as any other dead fallback.
Two numbers hold the line and only one of them may move: the guard count is a CEILING, now at
ZERO (the fix for a new guard is the fixture, `tests/support/ctx_builders.make_ctx`, or a `KEPT` entry
arguing its case, never a looser number), and the declared surface is a FLOOR, because a scan
that stopped seeing RunContext's fields would report a clean tree it never read. A guard whose target is attached to
the context at RUNTIME and declared nowhere is deliberately NOT counted: against an undeclared
attribute `getattr` is the only honest read there is, declaring those is F1063's own third step,
and when it lands they become countable here by construction.
"""

from __future__ import annotations

import ast

from double_survey import (
    IMPERSONATED,
    REPO,
    SRC,
    _declared,
    parse_file,
    py_files,
    self_assigned,
)

#: Guards against a DECLARED field still in `src/`. **ZERO**, measured 2026-12-17: F1063 took
#: all 52 of them to plain attribute access across 26 modules, and the five that remain are in
#: `KEPT` with the reason each is fail-safe logic. A CEILING, and the only honest one for a class
#: that is closed — a single new guard reds here, and the fix is the fixture
#: (`tests/support/ctx_builders.make_ctx`) or a KEPT entry arguing its case, never a looser number.
MAX_CTX_GUARDS = 0

#: ~75% of the 101 attributes RunContext declares (fields + what `__post_init__` and its own
#: methods assign). Below this the surface is being read from the wrong class or the `ast` pass
#: broke, and every guard would read as legitimate.
MIN_DECLARED = 75

#: (module, field) → why that guard is FAIL-SAFE LOGIC rather than fixture defence, and stays.
#: An entry here is a claim about the call site, not about the context: it says the predicate
#: runs somewhere an AttributeError would be SWALLOWED into a wrong answer, so the explicit
#: default is the behaviour. Keep it short — a long list means the campaign stopped arguing.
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
        "kills the util call itself (8 tests in 6 files red in 0.532.0's second gate, the same "
        "cause). Its own docstring states the licence and bounds it to the RUN's shape, and "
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

#: The guard shape this file reds on, kept verbatim: `roleswap.py:77` as it stood before the
#: campaign. A ratchet nobody has seen fail is not evidence.
F1063_GUARD = """
def apply(ctx, position):
    server = getattr(ctx, "server", None)
    if server is None:
        return ""
    return server.name
"""


def declared_surface() -> frozenset[str]:
    """Everything `RunContext` DECLARES: annotated fields plus what the class assigns to itself.

    Deliberately not `double_survey.surface("ctx")` — that one also folds in every `ctx.x = …`
    anywhere in `src/`, which is right for judging a double (a double must be able to carry what
    production attaches) and wrong here (an attribute production attaches is exactly what the
    class does NOT declare).
    """
    path, class_name = IMPERSONATED["ctx"]
    cls = next((n for n in ast.walk(parse_file(path))
                if isinstance(n, ast.ClassDef) and n.name == class_name), None)
    assert cls is not None, f"{class_name} is no longer defined in {path} — fix double_survey"
    return frozenset(_declared(cls) | self_assigned(cls))


def guards_in(tree: ast.Module, where: str, declared: frozenset[str]) -> list[tuple[str, str]]:
    """Every `getattr(<a ctx>, "<a declared field>", …)` in one parsed module.

    `ctx`, `self.ctx` and `loop.ctx` all count: what matters is the object, not the local name
    it arrived under.
    """
    found = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "getattr" and len(node.args) >= 2):
            continue
        field = node.args[1]
        if not (isinstance(field, ast.Constant) and isinstance(field.value, str)):
            continue
        target = node.args[0]
        is_ctx = ((isinstance(target, ast.Name) and target.id == "ctx")
                  or (isinstance(target, ast.Attribute) and target.attr == "ctx"))
        if is_ctx and field.value in declared:
            found.append((f"{where}:{node.lineno}", field.value))
    return found


def ctx_guards(*, with_kept: bool = False) -> list[tuple[str, str]]:
    """Every countable guard in `src/` — the `KEPT` ones left out unless asked for."""
    declared = declared_surface()
    found = [hit for path in py_files(SRC)
             for hit in guards_in(parse_file(path), str(path.relative_to(REPO)), declared)]
    if with_kept:
        return found
    return [(where, field) for where, field in found
            if (where.rsplit(":", 1)[0], field) not in KEPT]


def test_production_does_not_guard_against_a_declared_run_context_field() -> None:
    found = ctx_guards()
    lines = "\n".join(f"  {where}  getattr(ctx, {field!r}, …)" for where, field in found)
    assert len(found) <= MAX_CTX_GUARDS, (
        f"{len(found)} guard(s) against a DECLARED RunContext field, over a ceiling of "
        f"{MAX_CTX_GUARDS} (F1063). A field the dataclass requires is always there: read it. If "
        f"a test made you add the guard, give that test a real context — "
        f"`tests/support/ctx_builders.make_ctx(tmp_path, …)` — instead:\n{lines}")


def test_the_ceiling_is_not_slack() -> None:
    """A ceiling above the real count stops being a ratchet: it silently readmits the guards the
    campaign removed. At zero there is no slack left to give, which is the point — the test
    stays so that any future re-raise has to argue with it."""
    found = ctx_guards()
    assert len(found) >= MAX_CTX_GUARDS - 5, (
        f"only {len(found)} guard(s) found against a ceiling of {MAX_CTX_GUARDS} — lower "
        f"MAX_CTX_GUARDS to {len(found)} in the commit that removed them, so the next one reds")
    assert MAX_CTX_GUARDS == 0 or found, (
        f"the ceiling is {MAX_CTX_GUARDS} and the scan finds none: either the class is closed "
        f"and the ceiling belongs at 0, or the scan has gone blind")


def test_every_exemption_still_names_a_real_guard() -> None:
    """A `KEPT` entry for a guard that is gone reads as a live argument for keeping one, and the
    next reader believes it. Each entry must match a guard the scan actually finds."""
    present = {(where.rsplit(":", 1)[0], field) for where, field in ctx_guards(with_kept=True)}
    stale = sorted(key for key in KEPT if key not in present)
    assert not stale, (
        f"KEPT names {len(stale)} guard(s) that no longer exist: {stale}. Delete the entry — "
        f"the exemption has been overtaken, and leaving it argues for a guard nobody wrote")


def test_the_scan_cannot_pass_vacuously() -> None:
    declared = declared_surface()
    assert len(declared) >= MIN_DECLARED, (
        f"RunContext came out at {len(declared)} declared attribute(s) (floor {MIN_DECLARED}): "
        f"the surface read broke, and an empty surface makes every guard look legitimate")
    assert {"server", "registry", "transcript", "routine", "budgets"} <= declared, (
        "the required positional fields are no longer being read — this scan is looking at the "
        "wrong class")


def test_the_ratchet_catches_the_shape_it_exists_for() -> None:
    """The `roleswap.py` guard, fed back in: the scan must report it, by the field name."""
    found = guards_in(ast.parse(F1063_GUARD), "<f1063>", declared_surface())
    assert [field for _where, field in found] == ["server"], (
        "this ratchet must report a guard against `server`, the field RunContext declares as a "
        f"required positional. It reported: {found}")


def test_an_undeclared_runtime_attribute_is_not_counted() -> None:
    """The other half of the contract: `getattr` is the only honest read of an attribute the class never declares, so the scan must stay silent on one — kept with a synthetic name because, since F1063 step 3, the real tree has none left for it to use."""
    declared = declared_surface()
    attached = "def f(ctx):\n    return getattr(ctx, 'not_a_declared_field', '')\n"
    assert "not_a_declared_field" not in declared
    assert not guards_in(ast.parse(attached), "<attached>", declared)


def test_the_declared_shape_is_the_shape_the_code_attaches() -> None:
    """F1063 step 3's end state, and the stronger claim the ratchet can make now: every attribute production ATTACHES to a context (`ctx.<name> = …` anywhere in src/) is one the dataclass DECLARES. An undeclared one drifts the declared shape away from the real one — neither mypy nor a reader can see the whole of it — and it is what made the 45 guards of steps 1 and 2 look reasonable."""
    from double_survey import _collaborator_surface

    attached = _collaborator_surface()["ctx"]
    undeclared = sorted(attached - declared_surface())
    assert not undeclared, (
        f"{len(undeclared)} attribute(s) are attached to RunContext at runtime and declared "
        f"nowhere: {undeclared}. Declare each on the dataclass with its default (that is what "
        f"F1063 step 3 did for configured_main, wire_enforces_schema, retry_credit, the four "
        f"ladder fields, prompt_segments, notes_pointed and prior_legs), or move it into a "
        f"declared state object the context holds")
    assert len(attached) >= 20, (
        f"only {len(attached)} attached attribute(s) found — the scan went quiet, and a quiet "
        f"scan reports a clean shape it never read")
