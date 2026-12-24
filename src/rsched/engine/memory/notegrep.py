"""Search INSIDE one `.memory/` note — a `memory_read` carrying BOTH a `name` and `args`.

A mature note outgrows one observation (the paging fields exist for exactly that), so the
question a run reaches for is "where in this note is <term>". Addressing a note AND giving
search words used to be refused as a contradiction, and that refusal is the fleet's
most-repeated semantic one: well written, and teaching nothing, because what it taught was
that the thing cannot be asked for.

So the two fields together are their own read: the matching lines WITH their line numbers,
which is what makes the answer a ROUTE rather than a substitute for reading the note — the run
pages on from a number it was given (`_note_page` in `src/rsched/engine/memory/memops.py`). Word
matching mirrors the past-run search next door (`src/rsched/engine/memory/runsearch.py`): ALL the
words first, then ANY of them, and the observation says which it did.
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


def _words(terms: str) -> list[str]:
    """The search words, case-folded — punctuation is a separator, as in the past-run search."""
    return [w.casefold() for w in re.findall(r"\w+", terms)]


def find(name: str, path: Path, terms: str) -> dict:
    """The `memory_read` observation for a search inside ONE note."""
    out: dict = {"kind": "memory_read", "name": name, "grep": terms}
    words = _words(terms)
    if not words:
        return {**out, "error": "a search needs words in `args`"}
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    hits = [(n, ln) for n, ln in enumerate(lines, 1) if all(w in ln.casefold() for w in words)]
    broadened = False
    if not hits and len(words) > 1:
        # the same broadening the past-run search does, and said in the observation for the
        # same reason: a run must never read ANY-matches as ALL-matches
        hits = [(n, ln) for n, ln in enumerate(lines, 1) if any(w in ln.casefold() for w in words)]
        broadened = True
    return {**out, "lines": len(lines), "total": len(hits), "broadened": broadened,
            "matches": [{"line": n, "text": ln.strip()[:LINE_CHARS]} for n, ln in
                        hits[:MATCHES_SHOWN]]}


def render(obs: dict) -> str:
    """The observation text for an in-note search (`engine/observations/obs_files.py`)."""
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
