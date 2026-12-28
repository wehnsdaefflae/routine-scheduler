"""The host folders a user of the machine may see, as pure data: what one caller asks for, the
union of what a user's open leases ask for, and the steps from one such tree to the next.

A withheld path is one nobody named; there is no entry that says "hidden".
"""

from __future__ import annotations

import os
from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass

from .wire import RefusalError, fields

#: From weakest to strongest. `list` shows a directory with only its named entries.
MODES = ("list", "ro", "rw")


@dataclass(frozen=True)
class Entry:
    """One folder or file, by the absolute path it has on both sides."""

    path: str
    mode: str
    optional: bool = False


def parse(raw: object) -> tuple[Entry, ...]:
    """The entries of a request's `tree`; `bad_request` naming the first one that is none."""
    if not isinstance(raw, list):
        raise RefusalError("bad_request", "the tree is not a list")
    entries: dict[str, Entry] = {}
    for item in raw:
        if not isinstance(item, dict):
            raise RefusalError("bad_request", "a tree entry is not an object")
        row = fields({"optional": False, **item}, {"path": str, "mode": str, "optional": bool})
        path = row["path"]
        if (not path.startswith("/") or path.startswith("//") or path == "/" or "\0" in path
                or os.path.normpath(path) != path):
            raise RefusalError("bad_request", f"{path!r} is not a plain absolute path")
        if row["mode"] not in MODES:
            raise RefusalError("bad_request", f"{path}: {row['mode']!r} is not a mode "
                                              f"({', '.join(MODES)})")
        if path in entries:
            raise RefusalError("bad_request", f"{path} is named twice")
        entries[path] = Entry(path, row["mode"], row["optional"])
    return tuple(entries.values())


def _above(path: str) -> Iterator[str]:
    """Every directory above `path`, nearest first, without the root."""
    while path := path.rpartition("/")[0]:
        yield path


def _mode_in(tree: Mapping[str, Entry], path: str) -> str | None:
    """How `tree` shows `path`: by its own entry, or as part of a folder shown whole."""
    if path in tree:
        return tree[path].mode
    nearest = next((tree[up].mode for up in _above(path) if up in tree), None)
    return None if nearest == "list" else nearest


def union(trees: Iterable[Iterable[Entry]]) -> dict[str, Entry]:
    """One tree showing each path as the most permissive of `trees` does, so no lease loses what it
    asked for because another one is open. An entry that changes nothing is left out.
    """
    each = [{e.path: e for e in tree} for tree in trees]
    merged: dict[str, Entry] = {}
    for path in sorted({p for tree in each for p in tree}, key=_depth):
        mode = max((m for tree in each if (m := _mode_in(tree, path))), key=MODES.index)
        if mode != "list" and _mode_in(merged, path) == mode:
            continue
        optional = all(tree[path].optional for tree in each if path in tree)
        merged[path] = Entry(path, mode, optional)
    return merged


def _depth(path: str) -> tuple[int, str]:
    return path.count("/"), path


def _is_mount(tree: Mapping[str, Entry], path: str) -> bool:
    """Whether the entry covers what is beneath it: all do but a `list` that lies in no folder shown
    whole, which is a bare directory.
    """
    if tree[path].mode != "list":
        return True
    nearest = next((tree[up].mode for up in _above(path) if up in tree), "list")
    return nearest != "list"


def changes(old: Mapping[str, Entry], new: Mapping[str, Entry],
            stale: Collection[str] = ()) -> tuple[list[str], list[Entry]]:
    """(paths to take away, deepest first; entries to add, topmost first) from `old` to `new`.
    `stale` ones changed on the host behind an unchanged name.

    A folder that comes or goes above an unchanged entry would cover or carry off its mount, so
    that entry is taken away and added again.
    """
    differs = {p for p in old.keys() | new.keys()
               if p not in old or p not in new or p in stale or old[p].mode != new[p].mode}
    moving = {p for p in differs if any(p in tree and _is_mount(tree, p) for tree in (old, new))}
    again = {p for p in old.keys() & new.keys() if any(up in moving for up in _above(p))}
    touched = differs | again
    gone = sorted((p for p in touched if p in old), key=_depth, reverse=True)
    return gone, [new[p] for p in sorted((p for p in touched if p in new), key=_depth)]


def tops(tree: Mapping[str, Entry]) -> list[str]:
    """The entries no other one contains: what the guest binds; the rest comes along beneath."""
    return sorted(p for p in tree if not any(up in tree for up in _above(p)))
