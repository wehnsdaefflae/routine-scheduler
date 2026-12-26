"""The suite's test DOUBLES, read statically with `ast` — the extraction half of the
double-conformance floor. The rules that judge what this module finds, and the design record of
why each rule is shaped the way it is, live in tests/policy/test_double_conformance.py.
"""

from __future__ import annotations

import ast
from collections.abc import Iterable
from functools import cache
from pathlib import Path
from typing import NamedTuple

from tree_index import SRC, TESTS, Parsed, over

#: The two modules that READ doubles instead of building them — this one and the rules file whose
#: fixtures are INPUTS to the detectors. A fixture fed to a detector is not a suite double.
NOT_SUITE = frozenset({"double_survey.py", "test_double_conformance.py"})

#: The convention name an object carries in production parameters AND in test doubles → the real
#: class behind it. `routine` is a pydantic model whose surface is declared in the file as
#: ordinary annotated class attributes, so the same `ast` read covers it.
IMPERSONATED: dict[str, tuple[Path, str]] = {
    "loop": (SRC / "engine" / "loop" / "loop.py", "EngineLoop"),
    "ctx": (SRC / "engine" / "loop" / "run_context.py", "RunContext"),
    "budgets": (SRC / "engine" / "budgets" / "ledger.py", "Budgets"),
    "transcript": (SRC / "runs" / "transcript.py", "Transcript"),
    "routine": (SRC / "config" / "routine.py", "RoutineConfig"),
}

# Not covered: `ServerConfig`. Its doubles are stubs built around ONE field each and assigned in
# `__init__`, not config slices, so it would need a census of its own rather than a key here.

#: Hand-written stub classes → the convention name of what they impersonate (shape 3).
STUBS: dict[str, str] = {
    "_Loop": "loop", "_EngineLoop": "loop", "LadderLoop": "loop",
    "_Ctx": "ctx", "LadderCtx": "ctx", "_Context": "ctx", "_RunContext": "ctx",
    "_Budgets": "budgets", "_Transcript": "transcript",
    "_Routine": "routine",
}

#: Where a dataclass must live for `stand_ins()` to claim a namespace impersonates it: the
#: engine's own objects and the endpoint contracts production dispatches through. Measured, not
#: chosen — see the SCOPE paragraph in tests/policy/test_double_conformance.py for the counts that
#: rejected the whole of `src/rsched`.
SCOPE: tuple[str, ...] = ("endpoints", "engine")

#: The same measured set under the package layout: two engine-run modules that sit beside the run
#: store and the read models stay claimable, and two hook modules that sit under `engine/assists`
#: stay out — `_Dir(dir=…)` is one field wide, the shape that rejected the whole of `src/rsched`.
SCOPE_ALSO: tuple[str, ...] = ("readmodels/gatereplay.py", "runs/undo.py")
SCOPE_NOT: frozenset[str] = frozenset({"engine/assists/restart_hook.py",
                                       "engine/assists/points.py"})


class Double(NamedTuple):
    """One stand-in for a real class, as found in the suite's source."""

    where: str          # path:lineno
    impersonates: str   # a key of IMPERSONATED
    shape: str          # which of the three recognition shapes matched
    owner: str          # the stub class's name, or "" for a SimpleNamespace
    attrs: tuple[str, ...]


class StandIn(NamedTuple):
    """A `SimpleNamespace` the real dataclass would have constructed from the same keywords."""

    where: str          # path:lineno
    cls: str            # the dataclass it is a stand-in for
    module: str         # where that dataclass is defined, repo-relative
    kwargs: tuple[str, ...]


def _targets(node: ast.Assign | ast.AnnAssign | ast.AugAssign) -> list[ast.expr]:
    raw = list(node.targets) if isinstance(node, ast.Assign) else [node.target]
    out: list[ast.expr] = []
    for target in raw:
        out.extend(target.elts if isinstance(target, ast.Tuple | ast.List) else [target])
    return out


def _assignments(nodes: Iterable[ast.AST]) -> list[ast.Assign | ast.AnnAssign | ast.AugAssign]:
    return [n for n in nodes if isinstance(n, ast.Assign | ast.AnnAssign | ast.AugAssign)]


def _is_namespace(node: ast.expr) -> bool:
    """`SimpleNamespace(...)` — imported by name or reached as `types.SimpleNamespace`."""
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    return ((isinstance(func, ast.Name) and func.id == "SimpleNamespace")
            or (isinstance(func, ast.Attribute) and func.attr == "SimpleNamespace"))


def base_name(node: ast.expr) -> str | None:
    """The convention NAME an attribute access hangs off: `loop.x` → "loop", and
    `self.ctx.transcript.x` → "transcript". Production reaches these objects both ways, so the
    surface reader and the exemption guard must resolve them identically — a guard that only
    matched a bare local would have missed every `ctx.transcript.x` in `src/`.
    """
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def self_assigned(cls: ast.ClassDef) -> set[str]:
    """Every attribute the class's own methods assign to `self`."""
    return {t.attr for node in _assignments(ast.walk(cls)) for t in _targets(node)
            if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name)
            and t.value.id == "self"}


def declared(cls: ast.ClassDef) -> set[str]:
    """Class-level annotations and assignments, plus the names of its methods."""
    names: set[str] = set()
    for node in cls.body:
        if isinstance(node, ast.AnnAssign | ast.Assign):
            names |= {t.id for t in _targets(node) if isinstance(t, ast.Name)}
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            names.add(node.name)
    return names


class ClassFacts(NamedTuple):
    """What one class body says about its surface, without the tree it was read from."""

    declared: frozenset[str]        # annotated and assigned names, and its methods
    assigned: frozenset[str]        # what its methods set on `self`
    bases: tuple[str, ...]


@over(SRC)
def _attached(file: Parsed) -> dict[str, set[str]]:
    """`<name>.x = …` in one production module, per convention name."""
    found: dict[str, set[str]] = {}
    for node in _assignments(file.nodes):
        for target in _targets(node):
            if isinstance(target, ast.Attribute) and (
                    name := base_name(target.value)) in IMPERSONATED:
                found.setdefault(str(name), set()).add(target.attr)
    return found


@over(SRC)
def _classes(file: Parsed) -> dict[str, ClassFacts]:
    """Every class one production module defines, by name (the first of a name wins)."""
    found: dict[str, ClassFacts] = {}
    for node in file.nodes:
        if isinstance(node, ast.ClassDef) and node.name not in found:
            found[node.name] = ClassFacts(
                frozenset(declared(node)), frozenset(self_assigned(node)),
                tuple(name for base in node.bases if (name := base_name(base)) is not None))
    return found


def collaborator_surface(name: str) -> frozenset[str]:
    """`<name>.x = …` anywhere under `src/rsched`: what production attaches from outside."""
    return frozenset().union(*(found.get(name, ()) for found in _attached().values()))


def class_facts(name: str) -> ClassFacts:
    """The facts of the class the convention name `name` impersonates."""
    path, class_name = IMPERSONATED[name]
    facts = _classes()[path].get(class_name)
    assert facts is not None, f"{class_name} is no longer defined in {path} — fix IMPERSONATED"
    return facts


def _inherited(facts: ClassFacts) -> frozenset[str]:
    """What a class inherits from a base declared beside it under `src/rsched`.

    A class the suite impersonates may be SPLIT — `RunContext` takes its budget metering from
    `engine/budgets/metering.RunMetering` — and the methods that moved are still part of the
    surface a double must be able to carry.
    """
    names: frozenset[str] = frozenset()
    for base in facts.bases:
        found = next((classes[base] for classes in _classes().values() if base in classes), None)
        if found is not None:
            names |= found.declared | found.assigned | _inherited(found)
    return names


@cache
def surface(name: str) -> frozenset[str]:
    """The real attribute surface of the class `name` impersonates, read from its four places
    — its own body, what its methods assign to `self`, what production attaches from outside,
    and what it INHERITS from a base beside it (`_inherited`).
    """
    facts = class_facts(name)
    return facts.declared | facts.assigned | _inherited(facts) | collaborator_surface(name)


def _kwargs(call: ast.Call) -> tuple[str, ...]:
    return tuple(sorted(kw.arg for kw in call.keywords if kw.arg))


def doubles_in(nodes: Iterable[ast.AST], where: str) -> list[Double]:
    """Every double among one parsed module's nodes, by the three recognition shapes."""
    found: list[Double] = []
    for node in nodes:
        if isinstance(node, ast.Assign) and _is_namespace(node.value):
            assert isinstance(node.value, ast.Call)
            found.extend(Double(f"{where}:{node.lineno}", target.id, "assignment", "",
                                _kwargs(node.value))
                         for target in _targets(node)
                         if isinstance(target, ast.Name) and target.id in IMPERSONATED)
        if _is_namespace(node):
            assert isinstance(node, ast.Call)
            found.extend(Double(f"{where}:{kw.value.lineno}", str(kw.arg), "keyword", "",
                                _kwargs(kw.value))
                         for kw in node.keywords
                         if kw.arg in IMPERSONATED and _is_namespace(kw.value))
        if isinstance(node, ast.ClassDef) and node.name in STUBS:
            found.append(Double(f"{where}:{node.lineno}", STUBS[node.name], "stub class",
                                node.name, tuple(sorted(self_assigned(node)))))
    return found


@over(TESTS)
def _doubles(file: Parsed) -> list[Double]:
    return [] if file.path.name in NOT_SUITE else doubles_in(file.nodes, file.rel)


def suite_doubles() -> list[Double]:
    """Every double the suite builds."""
    return [double for found in _doubles().values() for double in found]


def _is_dataclass(cls: ast.ClassDef) -> bool:
    """`@dataclass` or `@dataclass(...)`, plain or reached as `dataclasses.dataclass`."""
    for dec in cls.decorator_list:
        func = dec.func if isinstance(dec, ast.Call) else dec
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        if name == "dataclass":
            return True
    return False


def _fields(cls: ast.ClassDef) -> tuple[frozenset[str], frozenset[str]]:
    """(every field, the fields that have NO default) from the class body's annotations."""
    every: set[str] = set()
    required: set[str] = set()
    for node in cls.body:
        if not isinstance(node, ast.AnnAssign) or not isinstance(node.target, ast.Name):
            continue
        head = node.annotation
        head = head.value if isinstance(head, ast.Subscript) else head
        if (isinstance(head, ast.Name) and head.id == "ClassVar") or (
                isinstance(head, ast.Attribute) and head.attr == "ClassVar"):
            continue
        every.add(node.target.id)
        if node.value is None:
            required.add(node.target.id)
    return frozenset(every), frozenset(required)


def _in_scope(path: Path) -> bool:
    rel = path.relative_to(SRC).as_posix()
    return rel in SCOPE_ALSO or (rel.split("/")[0] in SCOPE and rel not in SCOPE_NOT)


@over(SRC)
def _claimable(file: Parsed) -> list[tuple[str, str, frozenset[str], frozenset[str]]]:
    if not _in_scope(file.path):
        return []
    found = []
    for node in file.nodes:
        if isinstance(node, ast.ClassDef) and _is_dataclass(node) and not node.bases:
            every, required = _fields(node)
            if every and required:
                found.append((node.name, file.rel, every, required))
    return found


@cache
def scoped_dataclasses() -> tuple[tuple[str, str, frozenset[str], frozenset[str]], ...]:
    """Every dataclass in SCOPE a namespace could stand in for: (name, module, fields, required)."""
    return tuple(sorted(row for found in _claimable().values() for row in found))


def stand_ins_in(nodes: Iterable[ast.AST], where: str) -> list[StandIn]:
    """Every `SimpleNamespace(...)` among one module's nodes a scoped dataclass would have built."""
    found: list[StandIn] = []
    for node in nodes:
        if not _is_namespace(node):
            continue
        assert isinstance(node, ast.Call)
        if any(kw.arg is None for kw in node.keywords):
            continue
        kwargs = _kwargs(node)
        if not kwargs:
            continue
        named = frozenset(kwargs)
        hits = [(name, module) for name, module, every, required in scoped_dataclasses()
                if named <= every and required <= named]
        if len(hits) == 1:
            found.append(StandIn(f"{where}:{node.lineno}", hits[0][0], hits[0][1], kwargs))
    return found


@over(TESTS)
def _stand_ins(file: Parsed) -> list[StandIn]:
    return [] if file.path.name in NOT_SUITE else stand_ins_in(file.nodes, file.rel)


def stand_ins() -> list[StandIn]:
    """Every stand-in for a scoped dataclass in the suite."""
    return [stand_in for found in _stand_ins().values() for stand_in in found]


@over(TESTS)
def _keyworded(file: Parsed) -> int:
    if file.path.name in NOT_SUITE:
        return 0
    return sum(1 for node in file.nodes
               if isinstance(node, ast.Call) and _is_namespace(node) and _kwargs(node))


def namespace_sites() -> int:
    """How many keyworded `SimpleNamespace(...)` calls the stand-in scan actually examined."""
    return sum(_keyworded().values())
