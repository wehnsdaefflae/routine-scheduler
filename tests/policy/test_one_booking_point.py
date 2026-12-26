"""One function books spend against a run: `RunContext.add_usage`. It is what parks a background
thread's reading until a turn boundary, so a module folding into a run's `usage` by itself would
move the meter mid-turn. Folding into a total of one's own is free: the check reads the
destination alone."""

from __future__ import annotations

import ast

from tree_index import SRC, Parsed, over

BOOKING_POINT = "src/rsched/engine/loop/run_context.py"


@over(SRC)
def _folds_into_a_runs_usage(parsed: Parsed) -> list[str]:
    """Every `fold_usage(<something>.usage, …)`, where `.usage` is what a run is judged by."""
    return [f"{parsed.rel}:{node.lineno}" for node in parsed.nodes
            if isinstance(node, ast.Call) and node.args
            and getattr(node.func, "id", getattr(node.func, "attr", "")) == "fold_usage"
            and isinstance(node.args[0], ast.Attribute) and node.args[0].attr == "usage"]


def test_only_the_run_context_folds_into_a_runs_usage():
    """The scan finds the booking point itself, so it is reading the tree, and nothing else."""
    found = [hit for hits in _folds_into_a_runs_usage().values() for hit in hits]
    assert found and all(hit.startswith(BOOKING_POINT) for hit in found), found
