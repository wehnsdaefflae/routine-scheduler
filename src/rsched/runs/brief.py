"""The JOB BRIEF: one line the operator gives a run they start by hand, saying what THIS run is
for (`brief.json` in the run dir).

The runner writes it before the engine starts and the engine reads it once at boot, so it is in
the composed prompt from the first turn and never changes under a run. It seeds the run's first
goal: a briefed run answers for its goals instead of its recipe's `## Done when`.
"""

from __future__ import annotations

from pathlib import Path

from rsched.core.paths import atomic_write_json, read_json

FILE = "brief.json"
MAX_CHARS = 300


def write(run_dir: Path, text: str) -> None:
    """Store the brief as one line: whitespace collapsed, cut at `MAX_CHARS`."""
    atomic_write_json(Path(run_dir) / FILE, {"brief": " ".join(text.split())[:MAX_CHARS]})


def read(run_dir: Path) -> str:
    """This run's brief, or "" when it was started without one."""
    doc = read_json(Path(run_dir) / FILE)
    return str(doc.get("brief") or "").strip() if isinstance(doc, dict) else ""
