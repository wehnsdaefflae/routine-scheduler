"""F1063: production code may not defend itself against `RunContext` fields the dataclass
DECLARES — a `getattr(ctx, "server", None)` where the class says `server: ServerConfig` is a
fallback for a case that cannot arise, and the case it really covered was a test fixture, which
under the no-backwards-compatibility rule is the same defect shape as any other dead fallback.
Two numbers hold the line and only one of them may move: the guard count is a CEILING that falls
as the campaign lands (the fix for a new guard is the fixture, `tests/ctx_builders.make_ctx`,
never a looser ceiling), and the declared surface is a FLOOR, because a scan that stopped seeing
RunContext's fields would report a clean tree it never read. A guard whose target is attached to
the context at RUNTIME and declared nowhere is deliberately NOT counted: against an undeclared
attribute `getattr` is the only honest read there is, declaring those is F1063's own third step,
and when it lands they become countable here by construction.
"""

from __future__ import annotations

import ast

from tests.double_survey import (
    IMPERSONATED,
    REPO,
    SRC,
    _declared,
    parse_file,
    py_files,
    self_assigned,
)

#: Guards against a DECLARED field still in `src/`, measured 2026-12-17 after F1063's first
#: increment took decision_shadow.py (6), remind.py (4) and paramsalvage.py (4) to plain
#: attribute access. It was 52 before them. A CEILING: lower it as each module lands, and never
#: raise it — a new one means production is being written against a fixture again.
MAX_CTX_GUARDS = 38

#: ~75% of the 101 attributes RunContext declares (fields + what `__post_init__` and its own
#: methods assign). Below this the surface is being read from the wrong class or the `ast` pass
#: broke, and every guard would read as legitimate.
MIN_DECLARED = 75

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


def ctx_guards() -> list[tuple[str, str]]:
    declared = declared_surface()
    return [hit for path in py_files(SRC)
            for hit in guards_in(parse_file(path), str(path.relative_to(REPO)), declared)]


def test_production_does_not_guard_against_a_declared_run_context_field() -> None:
    found = ctx_guards()
    lines = "\n".join(f"  {where}  getattr(ctx, {field!r}, …)" for where, field in found)
    assert len(found) <= MAX_CTX_GUARDS, (
        f"{len(found)} guard(s) against a DECLARED RunContext field, over a ceiling of "
        f"{MAX_CTX_GUARDS} (F1063). A field the dataclass requires is always there: read it. If "
        f"a test made you add the guard, give that test a real context — "
        f"`tests/ctx_builders.make_ctx(tmp_path, …)` — instead:\n{lines}")


def test_the_ceiling_is_not_slack() -> None:
    """A ceiling left far above the real count stops being a ratchet: it silently readmits the
    guards the campaign removed. Kept within 5 of the measurement, so landing a module means
    lowering it in the same commit."""
    found = ctx_guards()
    assert len(found) >= MAX_CTX_GUARDS - 5, (
        f"only {len(found)} guard(s) found against a ceiling of {MAX_CTX_GUARDS} — lower "
        f"MAX_CTX_GUARDS to {len(found)} in the commit that removed them, so the next one reds")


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
    """The other half of the contract: `getattr` is the only honest read of an attribute the
    class never declares, so the scan must stay silent on one — otherwise the campaign's third
    step would be forced to delete guards that are doing real work."""
    attached = "def f(ctx):\n    return getattr(ctx, 'configured_main', '')\n"
    declared = declared_surface()
    assert "configured_main" not in declared, (
        "`configured_main` is attached at engine/roleswap.py:123 and declared nowhere — if it "
        "has since been declared, count it and lower the ceiling")
    assert not guards_in(ast.parse(attached), "<attached>", declared)
