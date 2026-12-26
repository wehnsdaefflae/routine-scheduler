"""A catalog model's `note` is ADVICE to the run that chooses. Only the settings page that stores
it and the action that tells it may read it: once something routes on it, an operator's sentence
is behaviour nobody tested (D279)."""

from __future__ import annotations

import ast

from tree_index import SRC, Parsed, over

READERS = {"src/rsched/engine/models/listmodels.py", "src/rsched/web/settings/models.py"}


@over(SRC)
def _reads(parsed: Parsed) -> tuple[str, list[int]]:
    """The lines of a file that read `.note` off a catalog model: a subscript of `models`, or a
    name the tree gives one (`mc`, `cfg`, `model`, `entry`)."""
    return parsed.rel, [
        node.lineno for node in parsed.nodes
        if isinstance(node, ast.Attribute) and node.attr == "note"
        and ((isinstance(node.value, ast.Name) and node.value.id in {"mc", "cfg", "model", "entry"})
             or (isinstance(node.value, ast.Subscript) and "models" in ast.unparse(node.value)))]


def test_only_its_two_surfaces_read_a_models_note():
    """Both are found, so a rename that blinds the scan fails here too."""
    readers = {rel for rel, lines in _reads().values() if lines}
    assert readers == READERS
