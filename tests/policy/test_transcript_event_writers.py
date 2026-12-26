"""Every event type the source writes to a transcript is in the closed vocabulary: the writer refuses
any other, which would be an exception at the moment the record was due."""

from __future__ import annotations

import ast

import tree_index
from rsched.runs.transcript import EVENT_TYPES


@tree_index.over(tree_index.SRC)
def _written(parsed: tree_index.Parsed) -> set[str]:
    """The literal types of the `….transcript.event("<type>", …)` calls of one module."""
    return {node.args[0].value for node in parsed.nodes
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == "event" and node.args
            and ast.unparse(node.func.value).endswith("transcript")
            and isinstance(node.args[0], ast.Constant)}


def test_every_type_the_source_writes_is_in_the_vocabulary():
    """The supervision's records among them, which are written on paths few runs take."""
    written = set().union(*_written().values())
    assert written >= {"oversight_dispatch", "oversight_directive", "oversight_skipped",
                       "oversight_no_directive", "oversight_failed"}
    assert written <= set(EVENT_TYPES)
