"""What a run read and wrote, per file — folded from its transcript's OBSERVATION events.

Observations rather than actions, so a user's slash command (which lands the same payloads
without a model turn) counts too. Child runs are included and flagged, and rows come back in
first-touched order: the run's file story, not an inventory. A relative path only means
something against the directory of the run that touched it, so each row also carries the
run-relative BASES it was seen under.
"""

from __future__ import annotations

from pathlib import Path

from rsched.core import memo

from .transcript import read_events

_READ_KINDS = frozenset({"read_file", "view_image"})
_WRITE_OPS = {"write_file": "writes", "edit_file": "edits"}


def touched(payload: dict) -> list[tuple[str, str, bool, int]]:
    """`(path, op-counter, failed, bytes)` per file one observation payload touched.

    The one reading of these payloads: the offline gate replay reads an archived observation
    through it, so it cannot disagree with the live record about what a run wrote.
    """
    kind = str(payload.get("kind") or "")
    if kind in _READ_KINDS:
        files = payload.get("files") or ([payload] if payload.get("path") else [])
        return [(str(f.get("path") or ""), "reads", bool(f.get("error")), 0)
                for f in files if isinstance(f, dict)]
    if op := _WRITE_OPS.get(kind):
        path = str(payload.get("path") or "")
        return [(path, op, bool(payload.get("error")),
                 int(payload.get("bytes") or 0))] if path else []
    return []


def file_activity(run_dir: Path) -> list[dict]:
    """`[{path, reads, writes, edits, bytes, errors, sub, bases}]` in first-touched order.

    `bytes` totals successful `write_file` payloads; a failed touch counts only under `errors`.
    `sub` marks a path any CHILD run touched, and `bases` names the run-relative directories it
    was touched under (`""` for the run itself, `sub/1` for a child), in first-touched order.
    Memoized on the run tree's transcripts and SHARED, never copied: treat the rows as read-only.
    """
    return memo.memoized_shared(f"files:{run_dir}", memo.transcript_paths(run_dir),
                                lambda: _file_activity(run_dir))


def _file_activity(run_dir: Path) -> list[dict]:
    rows: dict[str, dict] = {}
    # the run first, then each child in the order it was created (`sub/10` after `sub/2`)
    for d in memo.run_tree(run_dir):
        sub = d != run_dir
        base = d.relative_to(run_dir).as_posix() if sub else ""
        events, _ = read_events(d / "transcript.jsonl")
        for ev in events:
            if ev.get("type") != "observation":
                continue
            payload = ev.get("payload")
            for path, op, failed, nbytes in touched(payload if isinstance(payload, dict)
                                                    else {}):
                if not path:
                    continue
                row = rows.setdefault(path, {"path": path, "reads": 0, "writes": 0,
                                             "edits": 0, "bytes": 0, "errors": 0,
                                             "sub": False, "bases": []})
                if failed:
                    row["errors"] += 1
                else:
                    row[op] += 1
                    row["bytes"] += nbytes
                row["sub"] = row["sub"] or sub
                if base not in row["bases"]:
                    row["bases"].append(base)
    return list(rows.values())
