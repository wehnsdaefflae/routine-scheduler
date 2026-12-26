"""The finish path is imported when the engine boots, never at the finish. A module keeps the
bytecode of its boot, but an import inside a function resolves from disk when it runs, so a run that
outlives a release (or edits the engine itself) would meet its ending with an old caller and a new
module."""

from __future__ import annotations

import ast

from tree_index import SRC, Parsed

#: Module → the function-level imports it may keep. The guard around the gate imports it lazily
#: because at module scope that is a cycle; `pin` runs at boot, which is what makes it safe.
ALLOWED = {
    "engine/finish/gate.py": [],
    "engine/finish/rungs.py": [],
    "engine/goals/goalops.py": [],
    "engine/finish/finishstands.py": ["pin -> gate"],
}


def _lazy_imports(parsed: Parsed) -> list[str]:
    """`function -> name` for every import of this package inside a function body."""
    return [f"{func.name} -> {alias.name}"
            for func in parsed.nodes if isinstance(func, ast.FunctionDef | ast.AsyncFunctionDef)
            for node in ast.walk(func) if isinstance(node, ast.ImportFrom)
            and (node.level or (node.module or "").split(".")[0] == "rsched")
            for alias in node.names]


def test_the_finish_path_imports_nothing_at_the_finish():
    assert {name: _lazy_imports(Parsed(SRC / name)) for name in ALLOWED} == ALLOWED
