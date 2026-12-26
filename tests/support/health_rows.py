"""A health stream written by hand, for tests of what reads it."""

from __future__ import annotations

import json
from pathlib import Path

from rsched.core import memo


def write_health(routines_home: Path, rows: list[dict]) -> Path:
    """Make `rows` the whole stream of `routines_home`, as a new file no memo vouches for."""
    path = routines_home / ".control" / "health-events.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    memo.reset()
    return path
