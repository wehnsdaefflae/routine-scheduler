"""The grammar of `memory_read` and `memory_write` — their own fields, and what may be combined.

The schema side only: it reads no file. A `stale_after` or `verified` value the engine cannot
render is IGNORED, never refused: the note is the payload, and a malformed date must not cost it.
The observation names what was recorded instead.
"""

from __future__ import annotations

import re

from rsched.runs.finishline import iso_date

#: `verified.by`: the run itself, or a person — `human:<who>`, whose `<who>` is the verifier.
_BY_RE = re.compile(r"^(?:run|human:[a-z][a-z0-9._-]{0,31})$")

#: The paging fields, which only a read by `name` alone has a use for.
_PAGING = frozenset({"start_line", "start_char", "max_lines"})

ABOUT_FIELD = {
    "type": "string",
    "description": "memory_write: one-line INDEX entry — what this note holds + when to consult "
                   "it (the engine maintains .memory/INDEX.md from it)",
}
DELETE_FIELD = {
    "type": "boolean",
    "description": "memory_write: remove the note and its INDEX line (content/about not needed)",
}
STALE_AFTER_FIELD = {
    "type": "string",
    "description": "memory_write: set it when the note states what will date (a price, a "
                   "deadline, a version, someone's availability) — the date (YYYY-MM-DD) after "
                   "which it is not to be trusted unchecked. Past it the digest lists it under "
                   "its own heading, not among the notes to consult",
}
VERIFIED_FIELD = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "by": {"type": "string",
               "description": "`run` (this run checked it) or `human:<who>` — "
                              "`human:operator` for the user's own confirmation"},
        "at": {"type": "string", "description": "the date of that check (YYYY-MM-DD)"},
    },
    "description": "memory_write: OPTIONAL — who last checked this note against reality and "
                   "when, rendered in its INDEX line ('operator-verified 2026-10-02')",
}


def note_meta(action: dict) -> dict:
    """The renderable metadata a `memory_write` action carries — {} when it carries none."""
    out: dict = {}
    if date := iso_date(action.get("stale_after")):
        out["stale_after"] = date
    verified = action.get("verified")
    if isinstance(verified, dict):
        by, at = str(verified.get("by") or ""), iso_date(verified.get("at"))
        if at and _BY_RE.match(by):
            out["verified"] = {"by": by, "at": at}
    return out


def read_problems(action: dict, named: bool) -> list[str]:
    """What is wrong with a `memory_read` beyond its name's spelling: it must ADDRESS something
    (a note, the past runs, or words inside a note), and a search has no window, so a paging
    field beside one would be silently ignored.
    """
    problems = []
    if not named and not action.get("args"):
        problems.append("memory_read: pass 'name' (a note), 'args' (words to search your past "
                        "runs for), or BOTH (those words inside that note)")
    if action.get("args") and (paging := _PAGING & action.keys()):
        problems.append("memory_read: a SEARCH returns the lines that matched, with their "
                        f"numbers — it has no window to page, so {sorted(paging)} would be "
                        "ignored here; page a note read by 'name' alone")
    return problems
