"""The two child-run ceilings, `max_child_runs` and `max_child_depth`: a run's budgets read them
from the configured numbers, and an unknown spelling is reported rather than obeyed."""

from __future__ import annotations

from rsched.config import DEFAULT_BUDGETS, load_routine
from rsched.engine.budgets.ledger import Budgets


def test_a_runs_budgets_carry_the_configured_child_ceilings():
    b = Budgets.from_config({**DEFAULT_BUDGETS, "max_child_runs": 3, "max_child_depth": 1})
    assert (b.max_child_runs, b.max_child_depth) == (3, 1)


def test_an_unknown_ceiling_is_dropped_and_said_so(tmp_path):
    """A key the engine does not know leaves the DEFAULT in force, so a ceiling someone meant to
    lower must be a load problem and never a silent 8."""
    d = tmp_path / "routines" / "unknown-ceiling"
    (d / "state").mkdir(parents=True)
    (d / "routine.yaml").write_text(
        "name: Demo\nschedule: {}\nbudgets:\n  max_subruns: 2\n", encoding="utf-8")
    cfg, problems = load_routine(d)
    assert cfg.budgets["max_child_runs"] == DEFAULT_BUDGETS["max_child_runs"] == 8
    assert "max_subruns" not in cfg.budgets
    assert any("max_subruns" in p for p in problems), problems
