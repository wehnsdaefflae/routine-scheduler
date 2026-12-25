# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""dir-tree — list a directory tree to a bounded depth (no shell needed).

usage: gu dir-tree <root> [--depth <n>] [--max <n>] [--json]
calls: (none)
tags: files, listing, meta
net: none
fs: roots

Lists <root>'s own entries and those of every directory down to --depth levels below it
(default 2; 0 lists only the root's own), files with their sizes. Skips nothing by default.
Caps entries at --max (default 400). Data on stdout; diagnostics on stderr.

AN UNREADABLE DIRECTORY IS REPORTED, NEVER COUNTED AS EMPTY. A directory the walk cannot list
(permission denied, gone mid-walk, or outside this util's sandbox roots) is named on stderr and
in the result's `errors` list. If NOTHING could be listed the exit is 1, because `entries: 0`
with exit 0 would send the caller looking for files that were there all along."""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from collections.abc import Iterator
from typing import Any

Entry = dict[str, Any]


def walk(root: str, depth: int, errors: list[dict[str, str]]) -> Iterator[Entry]:
    """Each directory's files, then its subdirectories, both sorted, before descending. A
    directory that cannot be listed is added to `errors`."""
    def note(exc: OSError) -> None:
        # os.walk swallows a listing error unless it is handed one of these
        errors.append({"path": exc.filename or root, "error": exc.strerror or str(exc)})

    root_level = root.rstrip(os.sep).count(os.sep)
    for dirpath, dirnames, filenames in os.walk(root, onerror=note):
        if dirpath.rstrip(os.sep).count(os.sep) - root_level > depth:
            dirnames.clear()
            continue
        for name in sorted(filenames):
            path = os.path.join(dirpath, name)
            try:
                size = os.path.getsize(path)
            except OSError:
                size = -1
            yield {"path": os.path.relpath(path, root), "type": "file", "size": size}
        dirnames.sort()
        for name in dirnames:
            yield {"path": os.path.relpath(os.path.join(dirpath, name), root), "type": "dir",
                   "size": 0}


def run(root: str, depth: int = 2, max_n: int = 400) -> dict[str, Any]:
    """The listing as `--json` prints it; `truncated` once it holds `max_n` entries."""
    root = os.path.abspath(root)
    entries: list[Entry] = []
    errors: list[dict[str, str]] = []
    truncated = False
    for entry in walk(root, depth, errors):
        entries.append(entry)
        if len(entries) >= max_n:
            truncated = True
            break
    return {"root": root, "depth": depth, "truncated": truncated, "count": len(entries),
            "entries": entries, "errors": errors}


def selftest() -> int:
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, "a", "b"))
        with open(os.path.join(d, "a", "f.txt"), "w") as f:
            f.write("hi")
        res = run(d, depth=2)
        paths = {e["path"] for e in res["entries"]}
        assert "a" in paths, paths
        assert os.path.join("a", "f.txt") in paths, paths
        assert res["errors"] == [], res["errors"]
        # an unlistable root is an ERROR, not an empty directory
        blind = run(os.path.join(d, "nope"))
        assert blind["count"] == 0 and blind["errors"], blind
        assert blind["errors"][0]["path"].endswith("nope"), blind["errors"]
    print("selftest: ok", file=sys.stderr)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("root", nargs="?")
    ap.add_argument("--depth", type=int, default=2)
    ap.add_argument("--max", type=int, default=400)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)

    if args.selftest:
        return selftest()
    if not args.root:
        print("error: root required", file=sys.stderr)
        return 2
    try:
        res = run(args.root, depth=args.depth, max_n=args.max)
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    for err in res["errors"]:
        print(f"warning: cannot list {err['path']}: {err['error']}", file=sys.stderr)
    if res["errors"] and res["count"] == 0:
        print("error: nothing could be listed under "
              f"{res['root']} — the directory is unreadable, not empty. If the path is "
              "right, it is outside the fs roots this run granted: ask for a read root "
              "covering it, or list a directory inside one.", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(f"root: {res['root']}  entries: {res['count']}  "
              f"truncated: {res['truncated']}")
        for e in res["entries"]:
            tag = "d" if e["type"] == "dir" else "f"
            print(f"  {tag} {e['size']:>9} {e['path']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
