"""How a granted WRITE ROOT is mounted when a sealed path lies beneath it: entry by entry, the
sealed ones left out, so that no rule covers one of them.

A Landlock rule covers everything below its directory, so one rule on a root above a routine dir
would reopen what `ownseal` withholds there. Which paths are sealed follows the file gate
(`engine/files/seals.py`): every jailable row of `sealtable` in the run's own routine, and in
any other run directory the rows the gate refuses by name. What cannot be judged counts as
sealed, and a directory that would have to be listed and cannot be raises `OSError`.
"""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from rsched.fleet.incarnations import ARCHIVE

from . import sealtable

if TYPE_CHECKING:
    from collections.abc import Iterable

    from .sandbox import SandboxPolicy

_BY_NAME = tuple(s for s in sealtable.SEALS if s.jailed and s.by_name)


@dataclass
class _Node:
    """One path component of the sealed tree. `sealed` ends a sealed path; `workspace` is the tree
    beneath it a child run may still write (the outermost child workspace, inside the sealed
    `runs/`); `level` is a directory that takes a new run directory at any time, so it is
    expanded even while it is empty, and `judged` are the entries it had when it was looked at.
    """

    children: dict[str, _Node] = field(default_factory=dict)
    sealed: bool = False
    workspace: str = ""
    level: bool = False
    judged: set[str] = field(default_factory=set)

    def at(self, path: str) -> _Node:
        """The node of `path`, made on the way."""
        node = self
        for part in _parts(path):
            node = node.children.setdefault(part, _Node())
        return node


@dataclass
class Mounts:
    """What a set of write roots comes to: whole-tree rules `writable` and `readable`; `under`, the
    entries opened one by one, by directory; and `carved`, the roots that took.
    """

    writable: list[str] = field(default_factory=list)
    readable: list[str] = field(default_factory=list)
    under: dict[str, list[str]] = field(default_factory=dict)
    carved: list[str] = field(default_factory=list)


def resolved(roots: Iterable[Path | str]) -> list[str]:
    """Each root as the path it really is. A caller resolves ONCE and passes the answer on: a
    link replaced between two looks would be judged as one path and mounted as another.
    """
    return [os.path.realpath(r) for r in roots]


def mount_write_roots(policy: SandboxPolicy, roots: list[str]) -> Mounts:
    """The rules that open the `resolved` `roots` for writing without opening a sealed path. A
    root that is not one rule stays readable as a whole: the seal is against writes.
    """
    out = Mounts()
    tree = _sealed_tree(policy, roots)
    for root in roots:
        node = _meet(tree, root)
        if node is None or (node.sealed and node.workspace and _within(root, node.workspace)):
            out.writable.append(root)
            continue
        out.readable.append(root)
        if not node.sealed:
            _expand(root, node, out)
            out.carved.append(root)
        elif node.workspace and _within(node.workspace, root):
            out.writable.append(node.workspace)
    out.carved = sorted(set(out.carved))
    return out


def carved_roots(policy: SandboxPolicy) -> list[str]:
    """The write roots of `policy` that are mounted entry by entry, resolved."""
    roots = resolved(policy.write_roots)
    tree = _sealed_tree(policy, roots)
    return sorted({r for r in roots if (node := _meet(tree, r)) is not None and not node.sealed})


def _parts(path: str) -> list[str]:
    return [p for p in path.split("/") if p]


def _within(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip("/") + "/")


def _meet(tree: _Node, root: str) -> _Node | None:
    """The sealed node `root` lies in or at, else its own node when something sealed or a level
    lies at or beneath it, else None: the root is free.
    """
    node = tree
    for part in _parts(root):
        if (found := node.children.get(part)) is None:
            return None
        node = found
        if node.sealed:
            return node
    return node if node.children or node.level else None


def _expand(at: str, node: _Node, out: Mounts) -> None:
    """Open the directory `at` entry by entry, leaving out what `node` seals. A symlink is left
    out: a rule follows it, and a rule on the root never did. So is what arrived in a level after
    its entries were judged. A run directory that cannot be listed opens nothing.
    """
    try:
        with os.scandir(at) as entries:
            names = sorted(e.name for e in entries if not e.is_symlink()
                           and (not node.level or e.name in node.judged))
    except FileNotFoundError:
        return
    except OSError:
        if any(row.name in node.children for row in _BY_NAME):
            return
        raise
    out.under[at] = [n for n in names if n not in node.children]
    for name in names:
        if (child := node.children.get(name)) is None:
            continue
        if not child.sealed:
            _expand(f"{at.rstrip('/')}/{name}", child, out)
        elif child.workspace:
            out.writable.append(child.workspace)


def _sealed_tree(policy: SandboxPolicy, roots: list[str]) -> _Node:
    """Every sealed path and every level one of `roots` could reopen — an empty tree, nothing
    looked at, when there is no root.
    """
    tree = _Node()
    if not roots:
        return tree
    dirs = [str(d) for d in policy.routine_dirs]
    if not dirs and policy.own_dir is not None:
        dirs = [os.path.realpath(policy.own_dir)]
    if dirs:
        workspace = dirs[-2] if len(dirs) > 1 else ""
        for row in sealtable.jailed_seals(recipe_unlocked=policy.recipe_unlocked):
            _seal(tree, f"{dirs[-1]}/{row.name}", workspace if row.child_workspace_exempt else "")
    for home in policy.homes:
        level = os.path.realpath(home)
        run_dirs = _candidates(tree, level, roots, stores=True)
        run_dirs += _candidates(tree, os.path.realpath(Path(home) / ARCHIVE), roots)
        for run_dir in run_dirs:
            for row in _BY_NAME:
                if _may_exist(path := f"{run_dir}/{row.name}"):
                    _seal(tree, path)
    return tree


def _seal(tree: _Node, path: str, workspace: str = "") -> None:
    """Seal `path` at its own place and, when it is a link, at what it points to."""
    for at in (path, os.path.realpath(path)) if _is_link(path) else (path,):
        node = tree.at(at)
        node.workspace = node.workspace or workspace
        node.sealed = True


def _candidates(tree: _Node, level: str, roots: list[str], *, stores: bool = False) -> list[str]:
    """The directories in `level` that may be a run's and that one of `roots` contains or lies
    in. The level is listed only when a root covers it, and is then marked to be expanded. With
    `stores` its hidden entries are stores, never a run's: a file in one must not close it.
    """
    if not any(_within(level, r) for r in roots):
        depth = len(_parts(level))
        names = {_parts(r)[depth] for r in roots if _within(r, level)}
        return [f"{level.rstrip('/')}/{n}" for n in names if not (stores and n.startswith("."))]
    node = tree.at(level)
    node.level = True
    found = []
    try:
        with os.scandir(level) as entries:
            for e in entries:
                node.judged.add(e.name)
                if stores and e.name.startswith("."):
                    continue
                at = os.path.realpath(e.path) if _is_link(e.path) else e.path
                if any(_within(at, r) or _within(r, at) for r in roots):
                    found.append(at)
    except (FileNotFoundError, NotADirectoryError):
        return []
    return found


def _may_exist(path: str) -> bool:
    """Is there an entry at `path`? Only a definite no is a no."""
    try:
        os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True
    return True


def _is_link(path: str) -> bool:
    try:
        return stat.S_ISLNK(os.lstat(path).st_mode)
    except OSError:
        return False
