"""Search INSIDE one `.memory/` note — a `memory_read` carrying both a `name` and `args`.

A mature note outgrows one observation, so the answer is the matching lines WITH their numbers: a
route to page on from, never a substitute for reading the note. Words match as in the past-run
search (`runsearch`): ALL of them first, then ANY, and the observation says which.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

#: Matching lines listed before the remainder is counted instead.
MATCHES_SHOWN = 40

#: Characters of one matching line — a note's line is prose, and a match is a pointer to it.
LINE_CHARS = 300


def find(name: str, path: Path, terms: str) -> dict:
    """The `memory_read` observation for a search inside ONE note."""
    out: dict = {"kind": "memory_read", "name": name, "grep": terms}
    words = [w.casefold() for w in re.findall(r"\w+", terms)]
    if not words:
        return {**out, "error": "a search needs words in `args`"}
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    hits = [(n, ln) for n, ln in enumerate(lines, 1) if all(w in ln.casefold() for w in words)]
    broadened = False
    if not hits and len(words) > 1:
        # said in the observation: a run must never read ANY-matches as ALL-matches
        hits = [(n, ln) for n, ln in enumerate(lines, 1) if any(w in ln.casefold() for w in words)]
        broadened = True
    return {**out, "lines": len(lines), "total": len(hits), "broadened": broadened,
            "matches": [{"line": n, "text": ln.strip()[:LINE_CHARS]} for n, ln in
                        hits[:MATCHES_SHOWN]]}


def render(obs: dict) -> str:
    """The observation text for an in-note search."""
    name, terms = obs.get("name"), obs.get("grep")
    if err := obs.get("error"):
        return f"OBSERVATION (memory_read {name}.md search {terms!r} FAILED): {err}"
    total, lines = obs.get("total", 0), obs.get("lines", 0)
    if not total:
        return (f"OBSERVATION (memory_read {name}.md search {terms!r}): no line of this "
                f"{lines}-line note matched. The search is by word: try other or fewer words, "
                f"or read the note by `name` alone.")
    how = (" — no line had ALL the words, so these match ANY of them" if obs.get("broadened")
           else "")
    shown = obs.get("matches") or []
    more = (f"\n[... {total - len(shown)} more matching line(s) — narrow the words, or page the "
            f"note from a line number above]" if total > len(shown) else "")
    body = "\n".join(f"{m['line']}: {m['text']}" for m in shown)
    return (f"OBSERVATION (memory_read {name}.md search {terms!r}, {total} of {lines} lines "
            f"matched{how}) — read on from any line number below with `start_line`:\n"
            f"{body}{more}")
