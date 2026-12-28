"""A walk over a folder that was GRANTED to a run may never end: the folder can lie on a network share
that is slow or gone, and an engine held inside one step checks none of its own limits. Every place
that walks a tree, or lists a folder on behalf of a file action, is therefore named here with what it
walks, and one that meets a granted folder does it through `core/bounded.within_seconds`."""

from __future__ import annotations

import ast

from tree_index import SRC, Parsed, over

#: They meet folders the operator granted, so each has a time limit.
BOUNDED = {
    "engine/actions/shellwrite.py:_walk": "a shell command's write roots",
    "engine/files/fsops.py:_tree_size": "what a delete or a move takes",
    "engine/files/read.py:_listing_lines": "the directory a run reads",
    "engine/files/seals.py:search": "a tree about to be removed, for a sealed file",
}

#: They stay in folders the scheduler itself keeps, or in a process that is ended at a time limit.
OWN = {
    "cli/census.py:_scan_transcripts": "the archived runs",
    "core/migration_markers.py:policed_paths": "the package's source",
    "daemon/postdeploy_probe.py:_files_under": "the data homes, after a deploy",
    "engine/actions/authoring.py:_rule_holders": "the routines and conversations",
    "engine/actions/outbound.py:_unknown_target": "the routines",
    "engine/finish/deliverables.py:_new_files": "a run's own deliverable folders",
    "engine/observations/outputs.py:digest": "a routine's spilled outputs",
    "engine/prompt/digest.py:_artifacts": "a routine's artifacts",
    "readmodels/stats/recipe_size.py:_current_bytes": "a routine's recipe",
    "runs/handback.py:collect": "a child run's artifacts",
    "runs/retention.py:apply_retention": "a run's child runs",
    "sandbox/owncode.py:shared_packages": "the installed packages",
    "scheduling/gates/kit/kit_local.py:files_changed": "a granted folder, in a gate's own process",
    "web/conversations/background.py:_landed_files": "a task's artifacts",
    "web/files/artifacts.py:list_artifacts": "a run's artifacts",
}

_WALKS = ("walk", "fwalk", "rglob")
_LISTS = ("scandir", "listdir", "iterdir")


@over(SRC)
def _walkers(module: Parsed) -> set[str]:
    """The innermost functions of a module that walk a tree, and in the file actions' package those
    that list a folder."""
    rel = module.path.relative_to(SRC).as_posix()
    names = _WALKS + (_LISTS if rel.startswith(("engine/files/", "engine/actions/")) else ())
    found: set[str] = set()

    def visit(node: ast.AST, owner: str) -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            owner = node.name
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            of_ast = getattr(node.func.value, "id", "") == "ast"
            deep = node.func.attr == "glob" and any(
                "**" in str(a.value) for a in node.args if isinstance(a, ast.Constant))
            if (node.func.attr in names and not of_ast) or deep:
                found.add(f"{rel}:{owner}")
        for child in ast.iter_child_nodes(node):
            visit(child, owner)

    visit(module.tree, "")
    return found


def test_every_walk_over_a_tree_is_accounted_for():
    """A new one is a decision made here: which folders can it meet, and what ends it?"""
    assert set().union(*_walkers().values()) == BOUNDED.keys() | OWN.keys()


def test_a_walk_over_a_granted_folder_has_a_time_limit():
    texts = {row: (SRC / row.partition(":")[0]).read_text(encoding="utf-8") for row in BOUNDED}
    assert [row for row, text in texts.items() if "within_seconds(" not in text] == []
