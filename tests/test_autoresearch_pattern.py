"""The `autoresearch-a-method` seed pattern, held to what it promises: `test_seeds.py` and
`test_lint.py` lint whatever `library-seed/workflows/` happens to hold, which proves the LINTER
runs but not that THIS pattern carries the shape it was built to carry — and a hill-climb against
a fixed evaluator is worthless the moment its held-out split becomes material to design against,
so the two splits, the static check for the forbidden moves, and the skip while every ticket is
still running are the parts a later edit must not quietly drop.
"""

from pathlib import Path

import pytest

from rsched.library import library_docs
from rsched.library.taskcontract import names_a_record, pattern_problems
from rsched.library.workflows.pyworkflow import parse_py
from rsched.lint.lint import lint_workflow_py

SEED = Path(__file__).resolve().parents[1] / "library-seed"
SLUG = "autoresearch-a-method"
PATTERN = SEED / "workflows" / f"{SLUG}.py"


@pytest.fixture(scope="module")
def source() -> str:
    return PATTERN.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def meta(source) -> dict:
    return parse_py(source)


def test_the_pattern_lints_clean_against_the_shipped_rules(source):
    """The subject is this file, not the linter: a defect here fails naming the pattern."""
    rules = library_docs.slugs(SEED / "rules")
    problems = lint_workflow_py(source, filename=f"{SLUG}.py", rule_slugs=list(rules))
    assert problems == [], problems


def test_the_pattern_parses_into_the_catalog(meta):
    """`parse_py` is how creation, the catalog and `materialize` read it — slug, entry, phases."""
    assert meta["slug"] == SLUG == PATTERN.stem
    assert meta["has_main"], "no main(): the per-run control flow a run acts out"
    assert meta["phases"] == ["bootstrap", "iterating", "blocked"]
    assert len(meta["tags"]) >= 3


def test_the_contract_is_four_task_outcomes(source, meta):
    """d1–d4 as decided, each a task outcome: the engine keeps the run's own record."""
    done = meta["done_when"]
    assert [line.split(" · ")[0] for line in done] == ["d1", "d2", "d3", "d4"]
    assert [line.split(" · ")[1].split(" — ")[0] for line in done] == [
        "collect", "score", "submit", "update_research_record"]
    assert [line for line in done if names_a_record(line.split(" — ", 1)[1])] == []
    assert pattern_problems(source, meta, f"{SLUG}.py") == []


def test_every_contract_step_is_a_step_main_sequences(source, meta):
    """A DONE_WHEN line naming a step `main()` never calls accounts for work nobody does."""
    import ast

    tree = ast.parse(source)
    main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")
    called = {n.func.id for n in ast.walk(main)
              if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    for line in meta["done_when"]:
        step = line.split(" · ")[1].split(" — ")[0]
        assert step in called, f"{line.split(' · ')[0]} names {step}, which main() never calls"


def test_both_splits_are_in_the_contract(source, meta):
    """Tuning on TRAIN and judging on the held-out VALIDATION split is the whole discipline —
    a scoring line that forgot one split would let a routine climb its own evaluator."""
    scoring = next(line for line in meta["done_when"] if " · score — " in line)
    assert "TRAIN" in scoring and "VALIDATION" in scoring
    assert "reward hacking" in scoring, "train↑ with validation flat must be named, not implied"
    assert "SPLITS" in source and "held-out" in source


def test_the_guards_the_pattern_cannot_delegate_are_present(source):
    """Three guards are the pattern's own: the forbidden-move check before a score counts, the
    refusal to design out of held-out material, and the frozen evaluator."""
    for guard in ("ForbiddenMove", "ValidationLeak", "FORBIDDEN", "EVALUATOR"):
        assert guard in source, guard
    assert "never edited" in source or "never changed" in source


def test_the_pattern_states_what_only_a_routines_settings_can_hold(source):
    """The finish line, the `## Never` lines and the submission-holding reminder are routine
    config, not pattern fields. The pattern must SAY so, or a routine built on it inherits the
    discipline with no place for the half that binds."""
    head = source.split("# --- Parameter contract")[0]
    for owed in ("finish line", "## Never", "reminder"):
        assert owed in head, owed


def test_a_fire_with_no_finished_ticket_can_stop_without_designing(source, meta):
    """The run gate's skip has a counterpart inside the run: no new number, no new idea. A
    pattern that always designs something turns an idle fire into a guess on machine time."""
    assert "nothing_to_learn_from" in source
    assert "iterating" in meta["phases"]
    assert "skip" in source


def test_the_pattern_is_within_the_house_size_bar(source):
    """≤350 lines (CLAUDE.md Standards) — a pattern is read whole by every run that holds it."""
    assert len(source.splitlines()) <= 350
