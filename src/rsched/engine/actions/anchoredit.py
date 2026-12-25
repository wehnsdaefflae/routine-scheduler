"""EDIT MODE's anchor patch — the one rule every anchored revision shares (`write_util`,
`write_rule`, `memory_write`), so a guard taught to one kind cannot be missing from another.
"""

from __future__ import annotations


def anchor_edit(text: str, action: dict, *, current: str, verbatim_from: str,
                whole: str) -> tuple[str, str]:
    """`text` with the action's verbatim `anchor` replaced — every occurrence with `all: true`.
    Returns `(patched, "")`, or `("", reason)`, the teaching exit naming where to copy the
    anchor from.

    An EMPTY anchor is refused before it is counted: "" occurs between every two characters.
    """
    anchor = str(action.get("anchor") or "")
    if not anchor:
        return "", (f"pass either {whole} or a non-empty 'anchor' + 'replacement' (an "
                    "in-place revision)")
    count = text.count(anchor)
    if count == 0:
        return "", (f"anchor not found in {current} — copy it VERBATIM (whitespace included) "
                    f"from {verbatim_from}")
    if count > 1 and not action.get("all"):
        return "", (f"anchor occurs {count}× in {current} — extend it until unique, or set "
                    "all: true to replace every occurrence")
    return text.replace(anchor, str(action.get("replacement") or "")), ""
