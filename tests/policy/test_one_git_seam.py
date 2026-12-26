"""Every git call of the package goes through `libgit.git` and every commit through `libgit.commit`,
called where the write is made: the repository lock, the stale-lock check, the engine's own view of
a repository and the timeout that lets git clean up are all in there."""

from __future__ import annotations

import ast

from tree_index import SRC, Parsed, over

#: The files that start git themselves: the seam, and the gate kit's half that runs inside a jail,
#: where the package is not importable.
STARTS_GIT = {"git/libgit.py", "scheduling/gates/kit/kit_local.py"}


@over(SRC)
def _git_command_lines(file: Parsed) -> list[int]:
    """The lines of a list that begins with the word `git` and an argument."""
    return [n.lineno for n in file.nodes
            if isinstance(n, ast.List) and len(n.elts) > 1
            and isinstance(n.elts[0], ast.Constant) and n.elts[0].value == "git"]


@over(SRC)
def _commit_forwarders(file: Parsed) -> list[str]:
    """Every module-level function whose whole body is `return libgit.commit(...)`."""
    found = []
    for node in file.tree.body:
        if not isinstance(node, ast.FunctionDef):
            continue
        body = [s for s in node.body
                if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))]
        if (len(body) == 1 and isinstance(body[0], ast.Return)
                and isinstance(body[0].value, ast.Call)
                and ast.unparse(body[0].value.func) == "libgit.commit"):
            found.append(node.name)
    return found


def test_only_the_seam_starts_a_git():
    found = {p.relative_to(SRC).as_posix() for p, lines in _git_command_lines().items() if lines}
    assert found == STARTS_GIT, "run git through `libgit.git(home, ...)`"


def test_no_pass_through_forwarder_stands_in_front_of_libgit_commit():
    """A call site that cannot see which primitive it reaches cannot be reasoned about."""
    found = [f"{p.relative_to(SRC)}:{name}" for p, names in _commit_forwarders().items()
             for name in names]
    assert found == [], "call `libgit.commit(home, message, routines_home=…)` at the call site"
