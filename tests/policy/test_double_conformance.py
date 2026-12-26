"""The double-conformance floor, in BOTH directions: what a double ASSIGNS must exist on the
class it impersonates, and a `SimpleNamespace` the real dataclass would have CONSTRUCTED is not
allowed to exist. The first catches a name production does not have; the second a field the
stand-in LEFT OUT, which production reads next. The extraction is tests/support/double_survey.py.
"""

from __future__ import annotations

import ast

import pytest

from double_survey import (
    IMPERSONATED,
    STUBS,
    base_name,
    doubles_in,
    namespace_sites,
    scoped_dataclasses,
    stand_ins,
    stand_ins_in,
    suite_doubles,
    surface,
)
from tree_index import SRC, Parsed, over

#: (stub class, attribute) → why that attribute is RECORDING, not impersonation. A stub that
#: records what it was told (`self.events.append(...)`, read back by the test's own asserts)
#: carries bookkeeping the real class has no reason to have. The exemption cannot reopen the hole:
#: `test_an_exempt_recorder_is_never_read_by_production` reds the moment any src module reads
#: that name off the impersonated object.
RECORDERS: dict[tuple[str, str], str] = {
    ("_Transcript", "events"):
        "the stub's own recording list — the real Transcript.event() appends to a file, and "
        "these tests read the recording back instead (tests/engine/oversight/test_ladder_trigger.py:27, "
        "tests/engine/asks/test_grant_secrets.py:151)",
    ("_Ctx", "booked"):
        "the stub's own recording list — the real RunContext.add_usage() folds into `usage` "
        "under a lock, and what the spend seam must prove is WHICH readings reached it and "
        "which were refused, which the folded total cannot show (tests/engine/actions/test_util_spend.py:14)",
}

#: Floors at ~75% of the census: a detection that silently finds nothing must red, not pass.
MIN_DOUBLES: dict[str, int] = {"loop": 25, "ctx": 55, "budgets": 2, "transcript": 12,
                               "routine": 70}
#: Likewise ~75% of the real surfaces. A drop past these means extraction stopped seeing one of
#: the places a surface is declared, and every real attribute would start reading as a violation.
MIN_SURFACE: dict[str, int] = {"loop": 60, "ctx": 70, "budgets": 7, "transcript": 6,
                               "routine": 36}

#: Rule 2's floors are on its MACHINERY: claimable dataclasses, and keyworded `SimpleNamespace`
#: sites in tests/. Its healthy state is zero hits, which a scan that went quiet also reports.
MIN_SCOPED = 10
MIN_NAMESPACE_SITES = 330

#: What each detector must red on, kept verbatim from doubles that hid a real defect: a loop with
#: `subs` where production has `children` (F644), a config with two names it never declared
#: (F803), and a `Completion` missing the field production read next (F766).
FAKE_LOOP = """
class _Loop:
    def __init__(self, ctx, subs, says=()):
        self.ctx = ctx
        self.subs = subs
        self.turn_records = [{"say": s} for s in says]
"""
FAKE_ROUTINE = """
class _Routine:
    def __init__(self, tmp_path):
        self.dir = tmp_path
        self.slug = "worker"
        self.name = "Worker"
        self.instruction = "the brief the run was started with"
        self.task = "the brief, under its other name"
"""
STAND_IN = """
def test_denial_rides_the_schema_retry_cycle(tmp_path):
    completion = SimpleNamespace(parsed={"kind": "write_util"}, text="")
    candidate, problems = action_candidate(_loop(tmp_path), completion)
"""


@pytest.mark.parametrize("name", sorted(IMPERSONATED))
def test_every_attribute_a_double_assigns_exists_on_the_real_class(name: str) -> None:
    real = surface(name)
    bad = [(d.where, d.shape, attr) for d in suite_doubles() if d.impersonates == name
           for attr in d.attrs
           if attr not in real and (d.owner, attr) not in RECORDERS]
    _, class_name = IMPERSONATED[name]
    lines = "\n".join(f"  {where}  ({shape}) assigns {attr!r}" for where, shape, attr in bad)
    assert not bad, (
        f"{len(bad)} attribute(s) assigned by a double of {class_name} do not exist on it. "
        f"Fix the PRODUCTION name if the double is right, the double if it is not:\n{lines}")


def test_no_namespace_stands_in_for_a_real_dataclass() -> None:
    """Rule 2: a `SimpleNamespace` the real dataclass would have built is the violation."""
    bad = stand_ins()
    lines = "\n".join(
        f"  {s.where}  SimpleNamespace({', '.join(f'{k}=…' for k in s.kwargs)}) "
        f"→ {s.cls}({', '.join(f'{k}=…' for k in s.kwargs)})  [{s.module}]" for s in bad)
    assert not bad, (
        f"{len(bad)} SimpleNamespace stand-in(s) for a real dataclass — every field the class "
        f"requires is already supplied, so the real class constructs here and the hand-built "
        f"surface is a choice. The stand-in is missing whatever field production reads next. "
        f"Construct the dataclass, import it, and delete the namespace:\n{lines}")


@pytest.mark.parametrize("name", sorted(IMPERSONATED))
def test_the_check_cannot_pass_vacuously(name: str) -> None:
    """Rule 1's floors: a refactor that breaks detection or surface extraction reds here."""
    counts = {key: sum(1 for d in suite_doubles() if d.impersonates == key)
              for key in sorted(IMPERSONATED)}
    sizes = {key: len(surface(key)) for key in sorted(IMPERSONATED)}
    assert counts[name] >= MIN_DOUBLES[name], (
        f"only {counts[name]} double(s) of {name} found (floor {MIN_DOUBLES[name]}); all "
        f"counts {counts}. Detection broke, or the doubles moved to a shape this file does "
        f"not recognise — widen the shapes, never the floor")
    assert sizes[name] >= MIN_SURFACE[name], (
        f"the real surface of {name} came out at {sizes[name]} attributes (floor "
        f"{MIN_SURFACE[name]}); all sizes {sizes}. Surface extraction broke, and an empty "
        f"surface would call every real attribute a violation")


def test_the_stand_in_scan_cannot_pass_vacuously() -> None:
    """Rule 2's floors are on its MACHINERY, because its healthy state is zero hits."""
    scoped = scoped_dataclasses()
    names = {name for name, _m, _f, _r in scoped}
    sites = namespace_sites()
    assert len(scoped) >= MIN_SCOPED, (
        f"only {len(scoped)} claimable dataclass(es) found under endpoints/+engine/ (floor "
        f"{MIN_SCOPED}): {sorted(names)}. Discovery broke, and a stand-in scan with nothing to "
        f"compare against reports a clean tree it never read")
    assert sites >= MIN_NAMESPACE_SITES, (
        f"only {sites} keyworded SimpleNamespace site(s) walked in tests/ (floor "
        f"{MIN_NAMESPACE_SITES}) — the scan stopped seeing the suite's doubles")
    assert "Completion" in names, (
        "Completion is what every scripted endpoint in the suite returns — if it stops being "
        "discovered, this rule is checking the wrong tree")


def test_the_surface_follows_a_split_classs_base() -> None:
    """An impersonated class may be SPLIT, and what moved to its base is still surface a double
    must carry: read from the class body alone, honest doubles would red as violations."""
    real = surface("ctx")
    assert {"meter", "budget_spent", "budget_warning", "tokens_remaining",
            "turns_remaining"} <= real, "the inheritance read (double_survey._inherited) broke"
    assert "add_usage" in real, "…and the methods still on the class itself are not lost either"


#: (convention name, attribute) → the exemption it would be using, e.g.
#: ("transcript", "events") → "_Transcript.events".
EXEMPT = {(STUBS[stub], attr): f"{stub}.{attr}" for stub, attr in RECORDERS}


@over(SRC)
def _exempt_reads(file: Parsed) -> list[str]:
    return [f"{file.rel}:{node.lineno} reads {label}" for node in file.nodes
            if isinstance(node, ast.Attribute)
            and (label := EXEMPT.get((base_name(node.value) or "", node.attr)))]


def test_an_exempt_recorder_is_never_read_by_production() -> None:
    """An exemption may cover BOOKKEEPING, never a name production code dispatches through."""
    reads = [read for found in _exempt_reads().values() for read in found]
    assert reads == [], "drop the exemption from RECORDERS and fix whichever side is wrong"


@pytest.mark.parametrize(("source", "name", "wrong"), [
    (FAKE_LOOP, "loop", ["subs"]),
    (FAKE_ROUTINE, "routine", ["instruction", "task"]),
], ids=["loop", "routine"])
def test_a_double_with_a_name_the_class_never_had_is_reported(source, name, wrong) -> None:
    found = doubles_in(ast.walk(ast.parse(source)), "<fixture>")
    assert [d.impersonates for d in found] == [name], "the stub class was not recognised"
    assert sorted(a for d in found for a in d.attrs if a not in surface(name)) == wrong


def test_a_namespace_the_dataclass_would_have_built_is_reported() -> None:
    """Rule 1 is silent on it — both names it assigns are REAL `Completion` fields, and what
    breaks production is the field left out — which is the whole reason rule 2 exists."""
    nodes = tuple(ast.walk(ast.parse(STAND_IN)))
    assert [(s.cls, s.kwargs) for s in stand_ins_in(nodes, "<fixture>")] == [
        ("Completion", ("parsed", "text"))]
    assert doubles_in(nodes, "<fixture>") == []


@pytest.mark.parametrize(("name", "real", "never"), [
    # `_recipe_unlocked` is set only by a collaborator: without it the surface is being read
    # from the class's own module alone
    ("loop", {"children", "_recipe_unlocked"}, {"subs"}),
    # a run's brief is not a config field: a probe that finds one reads the display name
    ("routine", {"slug", "dir", "name", "models", "permissions"}, {"instruction", "task"}),
])
def test_the_real_surface_holds_the_real_names_and_not_the_misread_ones(name, real, never) -> None:
    assert real <= surface(name)
    assert not never & surface(name)


def test_a_completion_needs_only_its_text() -> None:
    """`parsed_rest` has a default, so a stand-in supplying only `parsed` and `text` still
    constructs — exactly why the stand-in is the thing that must not exist."""
    every, required = {name: (every, required)
                       for name, _m, every, required in scoped_dataclasses()}["Completion"]
    assert {"parsed", "text", "parsed_rest"} <= every
    assert required == {"text"}
