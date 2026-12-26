"""Each way the engine ends a command has its exit code defined in one place: the callable kinds share
one runner, and a copied constant drifts until one kind reports another's ending."""

from __future__ import annotations

import ast

import pytest

import tree_index

ENDINGS = ("TIMEOUT_EXIT", "ABORT_EXIT")


@tree_index.over(tree_index.SRC)
def _assigned(parsed: tree_index.Parsed) -> list[str]:
    return [n.id for n in parsed.nodes
            if isinstance(n, ast.Name) and n.id in ENDINGS and isinstance(n.ctx, ast.Store)]


@pytest.mark.parametrize("name", ENDINGS)
def test_an_endings_code_is_defined_only_beside_the_runner(name):
    definers = [path for path, names in _assigned().items() if name in names]
    assert definers == [tree_index.SRC / "execution" / "process.py"]
