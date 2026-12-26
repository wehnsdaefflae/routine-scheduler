"""A test module borrows a name from no other test module and from no conftest: a helper two files
share lives in a builder module under tests/support/, which the merge queue reads as reaching
every test, while one borrowed from a test module would read as reaching that module alone."""

from __future__ import annotations

import ast

from tree_index import TESTS, Parsed, over


@over(TESTS)
def _borrowed(file: Parsed) -> list[str]:
    """The test modules and conftests one file imports from, or imports whole."""
    named = [(node.module or "") for node in file.nodes if isinstance(node, ast.ImportFrom)]
    whole = [alias.name for node in file.nodes if isinstance(node, ast.Import)
             for alias in node.names]
    leaves = [name.rpartition(".")[2] for name in named + whole]
    return [leaf for leaf in leaves if leaf.startswith("test_") or leaf == "conftest"]


def test_no_test_module_borrows_from_another_or_from_a_conftest():
    offenders = [f"{path.relative_to(TESTS)} imports {name}"
                 for path, names in _borrowed().items() for name in names]
    assert offenders == [], "move the shared helper into a builder module:\n" + "\n".join(offenders)
