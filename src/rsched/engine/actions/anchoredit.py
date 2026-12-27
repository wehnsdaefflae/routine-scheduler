"""EDIT MODE's anchor patch — the one rule every anchored revision shares (`write_util`,
`write_rule`, `memory_write`), so a guard taught to one kind cannot be missing from another.

A refusal here says WHERE, not only how much: a caller told an anchor occurs four times, with no
line to look at, can only guess a longer one and spend another turn, and that is worst on exactly
the long notes where the repeat happens. So an ambiguous anchor names the lines it matched and a
missing one names the closest line there is.
"""

from __future__ import annotations

from difflib import SequenceMatcher

#: How many matching lines an ambiguous anchor names before the list is cut.
NAMED_LINES = 5
#: How alike a line must be to the anchor's own first line to be worth naming as the near miss.
NEAR_ENOUGH = 0.6


def _line_of(text: str, index: int) -> int:
    """The 1-based line the character at `index` sits on."""
    return text.count("\n", 0, index) + 1


def occurrence_lines(text: str, anchor: str) -> list[int]:
    """The 1-based line of every occurrence of `anchor` in `text`, in order."""
    lines: list[int] = []
    start = text.find(anchor)
    while start != -1:
        lines.append(_line_of(text, start))
        start = text.find(anchor, start + 1)
    return lines


def _where(lines: list[int]) -> str:
    """The occurrences as a phrase a caller can act on, cut at `NAMED_LINES`."""
    shown = ", ".join(str(n) for n in lines[:NAMED_LINES])
    return f"{shown} and {len(lines) - NAMED_LINES} more" if len(lines) > NAMED_LINES else shown


def nearest_line(text: str, anchor: str) -> tuple[int, str] | None:
    """The line most like the anchor's first line, with its number, or None when none is close.

    Only the anchor's FIRST line is compared: a multi-line anchor that fails usually fails on its
    opening, and comparing the whole of it against single lines would find nothing at all.
    """
    head = anchor.splitlines()[0].strip() if anchor.strip() else ""
    if not head:
        return None
    best, best_ratio = None, NEAR_ENOUGH
    for number, line in enumerate(text.splitlines(), start=1):
        ratio = SequenceMatcher(None, head, line.strip()).ratio()
        if ratio > best_ratio:
            best, best_ratio = (number, line), ratio
    return best


def anchor_edit(text: str, action: dict, *, current: str, verbatim_from: str,
                whole: str) -> tuple[str, str]:
    """`text` with the action's verbatim `anchor` replaced — every occurrence with `all: true`.
    Returns `(patched, "")`, or `("", reason)`, the teaching exit naming where to copy the
    anchor from and which lines it did or did not match.

    An EMPTY anchor is refused before it is counted: "" occurs between every two characters.
    """
    anchor = str(action.get("anchor") or "")
    if not anchor:
        return "", (f"pass either {whole} or a non-empty 'anchor' + 'replacement' (an "
                    "in-place revision)")
    lines = occurrence_lines(text, anchor)
    if not lines:
        near = nearest_line(text, anchor)
        where = (f" — the closest line is {near[0]}: {near[1].strip()[:120]!r}" if near
                 else " — no line in it resembles the anchor's first line")
        return "", (f"anchor not found in {current} — copy it VERBATIM (whitespace included) "
                    f"from {verbatim_from}{where}")
    if len(lines) > 1 and not action.get("all"):
        return "", (f"anchor occurs {len(lines)}× in {current}, at line(s) {_where(lines)} — "
                    "extend it until unique, or set all: true to replace every occurrence")
    return text.replace(anchor, str(action.get("replacement") or "")), ""
