"""The module naming the sealed entries stays a leaf, so that every module writing one can read it."""

import ast
from pathlib import Path

from rsched.sandbox import sealednames


def test_the_sealed_names_module_imports_nothing_of_this_project():
    """The modules that write the sealed entries read their name from `sealednames`, and the
    table's own imports reach those modules — so one project import there closes a cycle.
    """
    tree = ast.parse(Path(sealednames.__file__).read_text(encoding="utf-8"))
    imported = {node.module if isinstance(node, ast.ImportFrom) else node.names[0].name
                for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))}
    assert imported == {"__future__"}
