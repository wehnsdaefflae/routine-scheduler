"""Three declared vocabularies held to their declarations where a value ENTERS the stream: the
`reason` of a wrong-turn health row, a hook's `delivery`, and the point names the engine's own
seams fire at. Each writer is deliberately best-effort or lenient — `wrongturn.record` swallows
every exception, `hooks.from_record` keeps a value it does not know — so a misspelt value is
filed, counted by no reader, and raises nothing; the check therefore lives at the call sites,
read off the shipped source."""

from __future__ import annotations

import ast

from rsched.engine.assists import points
from rsched.engine.finish import rungs
from rsched.engine.loop.wrongturn import REASONS
from rsched.hooks.model import DELIVERIES, HOLDING_KINDS
from tree_index import SRC, Parsed, over


def _literals(node: ast.AST) -> set[str]:
    """The strings a literal, or either arm of a conditional between two, evaluates to."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.IfExp):
        return _literals(node.body) | _literals(node.orelse)
    return set()


def _module_constants(file: Parsed) -> dict[str, set[str]]:
    """Module-level names bound to a string literal, so a call naming a constant is read too."""
    bound: dict[str, set[str]] = {}
    for node in file.tree.body:
        targets = (node.targets if isinstance(node, ast.Assign)
                   else [node.target] if isinstance(node, ast.AnnAssign) and node.value else [])
        for target in targets:
            if isinstance(target, ast.Name) and (found := _literals(node.value)):
                bound[target.id] = found
    return bound


def _resolved(node: ast.AST, bound: dict[str, set[str]]) -> set[str]:
    """What this argument can be: its own literals, or the module constant it names."""
    return _literals(node) or (bound.get(node.id, set()) if isinstance(node, ast.Name) else set())


def _called(node: ast.Call) -> str:
    """The name a call spells last — `record` for `wrongturn.record(...)`."""
    func = node.func
    return func.attr if isinstance(func, ast.Attribute) else str(getattr(func, "id", ""))


def _receiver(node: ast.Call) -> str:
    """The name a method call is made ON — `wrongturn` for `wrongturn.record(...)`, else ""."""
    func = node.func
    return (func.value.id if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name)
            else "")


# ── the `reason` of a wrong-turn row ──────────────────────────────────────────────────────────

@over(SRC)
def _reasons_written(file: Parsed) -> list[tuple[str, frozenset[str]]]:
    bound = _module_constants(file)
    found = []
    for node in file.nodes:
        if not (isinstance(node, ast.Call) and _called(node) == "record"
                and _receiver(node) == "wrongturn"):
            continue
        arg = (node.args[1] if len(node.args) > 1
               else next((kw.value for kw in node.keywords if kw.arg == "reason"), None))
        values = _resolved(arg, bound) if arg is not None else set()
        found.append((f"{file.rel}:{node.lineno}", frozenset(values)))
    return found


@over(SRC)
def _record_imported_bare(file: Parsed) -> list[str]:
    """`from ...wrongturn import record` — a spelling this walk could not follow."""
    return [f"{file.rel}:{node.lineno}" for node in file.nodes
            if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("wrongturn")
            and any(alias.name == "record" for alias in node.names)]


def test_every_reason_a_call_site_files_is_in_the_declared_vocabulary():
    """The evidence page counts the stream per reason, and `record` is wrapped in a bare except,
    so a misspelt one is written as a kind nobody counts and nothing is raised."""
    sites = [site for found in _reasons_written().values() for site in found]
    assert len(sites) >= 5, f"only {len(sites)} `wrongturn.record` call sites read: the walk broke"
    unknown = [f"{where}: {sorted(set(values) - set(REASONS))}"
               for where, values in sites if not set(values) <= set(REASONS)]
    assert unknown == [], "reasons filed that `wrongturn.REASONS` does not declare"
    assert [where for where, values in sites if not values] == [], (
        "a reason this walk cannot read is one no check can hold: pass a literal from REASONS")
    bare = [site for found in _record_imported_bare().values() for site in found]
    assert bare == [], "import the module, not `record`, so its reasons stay readable"


def test_every_declared_reason_is_filed_somewhere():
    """A declared reason nothing writes sends a reader of the evidence page after a kind that
    cannot arrive."""
    filed = {value for found in _reasons_written().values() for _, values in found
             for value in values}
    assert set(REASONS) - filed == set()


# ── a hook's `delivery` ───────────────────────────────────────────────────────────────────────

@over(SRC)
def _deliveries_written(file: Parsed) -> list[tuple[str, frozenset[str]]]:
    """Every `Hook(...)` built in this tree, with the deliveries its `delivery=` can be. A value
    that is not a literal is left empty: `from_record` reads what a newer build wrote."""
    bound = _module_constants(file)
    found = []
    for node in file.nodes:
        if not (isinstance(node, ast.Call) and _called(node) == "Hook"):
            continue
        arg = next((kw.value for kw in node.keywords if kw.arg == "delivery"), None)
        values = _resolved(arg, bound) if arg is not None else set()
        found.append((f"{file.rel}:{node.lineno}", frozenset(values)))
    return found


def test_every_delivery_a_writer_sets_is_in_the_declared_vocabulary():
    """Every reader of the hook stream filters on the delivery, and the reader is lenient by
    design, so an unknown one is kept as written and shown by nothing."""
    sites = [site for found in _deliveries_written().values() for site in found]
    assert len(sites) >= 8, f"only {len(sites)} `Hook(...)` constructions read: the walk broke"
    unknown = [f"{where}: {sorted(set(values) - set(DELIVERIES))}"
               for where, values in sites if not set(values) <= set(DELIVERIES)]
    assert unknown == [], "hook deliveries written that `hooks.model.DELIVERIES` does not declare"


#: A declared delivery no mechanism writes yet, with its reason — the counterpart of the
#: unknown-value check, so the tuple cannot quietly grow a value nothing can ever produce.
_RESERVED_DELIVERIES = {
    "decisions_page": "the operator's questions have their own store; no hook writer sets it",
}


def test_every_declared_delivery_is_written_by_some_mechanism():
    """A delivery no mechanism writes is a control path the stream can never show, so one that
    has no writer is named here with why rather than left to read as live."""
    written = {value for found in _deliveries_written().values() for _, values in found
               for value in values}
    assert set(DELIVERIES) - written == set(_RESERVED_DELIVERIES)
    assert set(_RESERVED_DELIVERIES) <= set(DELIVERIES)


# ── the point names the engine fires at ───────────────────────────────────────────────────────

#: The hook-point functions that take a point, an assist moment or a trigger kind, with the
#: vocabulary each first argument is held to.
_POINT_CALLS = {"allows": "point", "firing": "point", "for_moment": "moment",
                "for_trigger": "kind"}


@over(SRC)
def _point_names_passed(file: Parsed) -> list[tuple[str, str, frozenset[str]]]:
    bound = _module_constants(file)
    found = []
    for node in file.nodes:
        if not (isinstance(node, ast.Call) and (held := _POINT_CALLS.get(_called(node)))):
            continue
        values = _resolved(node.args[0], bound) if node.args else set()
        if values:
            found.append((f"{file.rel}:{node.lineno}", held, frozenset(values)))
    return found


def test_every_point_name_a_seam_passes_is_declared():
    """An undeclared point is inert at the evaluator and raises nothing, so a hook point nobody
    fires reads exactly like one whose candidates never matched."""
    declared = {"point": set(points.POINTS), "moment": set(points.ASSIST_MOMENTS),
                "kind": set(points.TRIGGER_POINTS)}
    passed = [site for found in _point_names_passed().values() for site in found]
    assert len(passed) >= 2, f"only {len(passed)} point names read: the walk broke, not the code"
    unknown = [f"{where}: {held} {sorted(set(values) - declared[held])}"
               for where, held, values in passed if not set(values) <= declared[held]]
    assert unknown == [], "names passed to the hook-point evaluator that its tables do not hold"


def test_the_mappings_onto_a_point_name_a_point_that_exists():
    """A mistyped value makes its moment or trigger kind fire nothing, which is what a moment
    with no live rule also looks like."""
    assert set(points.ASSIST_MOMENTS.values()) <= set(points.POINTS)
    assert set(points.TRIGGER_POINTS.values()) <= set(points.POINTS)


def test_every_seam_that_holds_fires_at_a_point_that_can_hold():
    """`HOLDING_POINTS` is what says an action can still be stopped; a seam naming a free point
    would hold nothing and tell no one, since a point that cannot carry `hold` fires nothing."""
    assert rungs.POINT in points.HOLDING_POINTS
    assert points.for_moment("pre-action") in points.HOLDING_POINTS
    for kind in HOLDING_KINDS:
        assert points.for_trigger(kind) in points.HOLDING_POINTS, kind
    assert _assist_hold_moment() in points.HOLDING_POINTS


def _assist_hold_moment() -> str:
    """The moment `assist.hold` asks the evaluator for, read off the shipped source."""
    tree = ast.parse((SRC / "engine" / "assists" / "assist.py").read_text(encoding="utf-8"))
    hold = next(node for node in ast.walk(tree)
                if isinstance(node, ast.FunctionDef) and node.name == "hold")
    moments = {value for node in ast.walk(hold) if isinstance(node, ast.Call)
               for arg in node.args[1:2] for value in _literals(arg)}
    assert len(moments) == 1, f"`assist.hold` names {sorted(moments)}, not one moment"
    return moments.pop()
