"""A test module borrows a name from no other test module and from no conftest (D256): a helper
two files share lives in a builder module, which the merge queue reads as reaching every test —
one borrowed from a test module it would read as reaching that module alone. Importing a conftest
WHOLE, to test its own session hooks, is not borrowing."""

from __future__ import annotations

import ast
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1]


def _borrowed(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    sources = [(node.module or "").rpartition(".")[2]
               for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    whole = [a.name for node in ast.walk(tree) if isinstance(node, ast.Import) for a in node.names]
    return ([s for s in sources if s.startswith("test_") or s == "conftest"]
            + [w for w in whole if w.rpartition(".")[2].startswith("test_")])


def test_no_test_module_borrows_from_another_or_from_a_conftest():
    offenders = [f"{path.relative_to(TESTS)} imports from {name}"
                 for path in sorted(TESTS.rglob("*.py")) for name in _borrowed(path)]
    assert offenders == [], "move the shared helper into a builder module:\n" + "\n".join(offenders)
