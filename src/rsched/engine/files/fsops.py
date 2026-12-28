"""`delete`, `move` and `mkdir` — the filesystem actions that need no shell.

They stand behind the same seals as a write. A delete or a move acts on the ENTRY it names, as
`rm` and `mv` do: a link is removed or relocated, never what it points to. Outside the routine's
own dir it also needs the path to have been seen this run (`grounding`).
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from functools import partial
from pathlib import Path

from rsched.core.bounded import within_seconds
from rsched.core.paths import expand
from rsched.engine.loop.run_context import RunContext, resolve_action_path

from . import grounding, seals

#: Seconds a delete or a move may spend on adding up what it takes.
SIZE_S = 3.0


def _entry(ctx: RunContext, raw: str) -> Path:
    """The directory entry an action NAMES: the parent resolved and jailed like any path, the
    final component left unresolved.
    """
    p = expand(raw)
    if p.name in ("", ".", ".."):
        return resolve_action_path(ctx, raw, write=True)
    return resolve_action_path(ctx, str(p.parent), write=True) / p.name


def _present(path: Path) -> bool:
    """Is there an entry here — a dangling link included?"""
    return path.exists() or path.is_symlink()


def _is_tree(path: Path) -> bool:
    """Is this entry a directory itself, rather than a link to one?"""
    return path.is_dir() and not path.is_symlink()


def _size(path: Path) -> int | None:
    """The bytes an entry holds: a tree's files summed, a link's own size, never its target's. None
    for a tree that takes longer than SIZE_S to add up: the figure is a courtesy to the reader.
    """
    if not _is_tree(path):
        return path.lstat().st_size
    return within_seconds(SIZE_S, partial(_tree_size, path))


def _tree_size(path: Path, expired: Callable[[], bool]) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            if expired():
                return total
            try:
                total += (Path(root) / f).stat().st_size
            except OSError:
                pass
    return total


def do_delete(action: dict, ctx: RunContext) -> dict:
    """Remove a file, a link, or — with `recursive` — a whole directory tree."""
    def refused(error: str) -> dict:
        return {"kind": "delete", "path": action["path"], "error": error}

    try:
        path = _entry(ctx, action["path"])
        if err := seals.write_gate(ctx, path, creates=False):
            return refused(err)
        if not _present(path):
            return refused("no such path — read_file its parent directory (a directory "
                           "reads as its listing) to see what is actually there")
        if len(path.parts) == 1:                     # the filesystem root is its only part
            return refused("refusing to delete a filesystem-root path")
        if err := grounding.unseen_removal(ctx, path, "deletes"):
            return refused(err)
        tree = _is_tree(path)
        if tree and not action.get("recursive"):
            return refused("path is a directory — pass recursive: true to remove the "
                           "whole tree (a stray call must not be able to wipe one)")
        freed = _size(path)
        what = "dir" if tree else "link" if path.is_symlink() else "file"
        if tree:
            shutil.rmtree(path)
        else:
            path.unlink()
    except OSError as exc:
        return refused(str(exc))
    return {"kind": "delete", "path": action["path"], "type": what,
            **({} if freed is None else {"bytes_freed": freed}), "removed": True}


def do_move(action: dict, ctx: RunContext) -> dict:
    """Relocate an entry to a path that does not exist yet, creating its parents."""
    def refused(error: str) -> dict:
        return {"kind": "move", "src": action["src"], "dst": action["dst"], "error": error}

    try:
        src, dst = _entry(ctx, action["src"]), _entry(ctx, action["dst"])
        if err := seals.write_gate(ctx, src, creates=False):
            return refused(f"src: {err}")
        if err := seals.write_gate(ctx, dst):
            return refused(f"dst: {err}")
        if not _present(src):
            return refused("no such source path — read_file its parent directory (a "
                           "directory reads as its listing) to see what is actually there")
        if _present(dst):
            return refused("destination already exists — move refuses to overwrite; "
                           "delete it first if the replacement is really wanted")
        if err := grounding.unseen_removal(ctx, src, "moves"):
            return refused(err)
        moved = _size(src)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
    except OSError as exc:
        return refused(str(exc))
    return {"kind": "move", "src": action["src"], "dst": action["dst"],
            **({} if moved is None else {"bytes_moved": moved}), "moved": True}


def do_mkdir(action: dict, ctx: RunContext) -> dict:
    """Create a directory; `parents` also creates its ancestors and accepts an existing one."""
    def refused(error: str) -> dict:
        return {"kind": "mkdir", "path": action["path"], "error": error}

    parents = bool(action.get("parents"))
    try:
        path = resolve_action_path(ctx, action["path"], write=True)
        if err := seals.write_gate(ctx, path):
            return refused(err)
        existed = path.is_dir()
        if existed and not parents:
            return refused("path already exists — pass parents: true to treat that as success")
        path.mkdir(parents=parents, exist_ok=parents)
    except OSError as exc:
        return refused(str(exc))
    return {"kind": "mkdir", "path": action["path"], "created": not existed}
