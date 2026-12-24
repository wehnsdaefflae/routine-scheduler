"""Prose that names a TOOL where it should name the capability it needs.

A tool changes under the document that names it, so no rule, pattern, playbook or recipe spells
one out. Library lint, the recipe checks and the engine's recipe write gate all ask here. What is
matched is the CALL FORM, never a catalog of names: "the mail account" is ordinary English, and
reading the library would make every caller depend on it.
"""

from __future__ import annotations

import re

#: `gu <name>` (a shell or script line) or `util name=<name>` (the action's own form).
_TOOL_CALL = re.compile(r"(?:\bgu\s+|\butil\s+name=\[?\"?)([a-z][a-z0-9-]{2,})\b")
#: The catalog's own verbs: telling a run to look a capability up is the opposite of a breach.
_CATALOG_VERBS = frozenset({"list", "search"})


def tool_names(text: str, *, filename: str, subject: str) -> list[str]:
    """One finding per tool `text` calls, reported under `filename`; `subject` is whose prose it
    is ("a recipe", "library prose"). A tool named as the THING being judged is not a call.
    """
    return [f"{filename}: names the tool `{tool}` — {subject} names the CAPABILITY it needs, "
            f"never a tool or its flags. Rewrite this step to name the capability instead; "
            f"retain service/protocol names and discover the tool from the live catalog "
            f"(the operator's standing order, 2026-11-13): tools change under the document"
            for tool in sorted({m.group(1) for m in _TOOL_CALL.finditer(text)
                                if m[1] not in _CATALOG_VERBS and not _library_subject(text, m)})]


_LIBRARY_REPO = (r"(?:~|/home/[^/\s`]+)/\.local/share/"
                 r"routine-scheduler-libraries/?(?=\s|`|$)")


def _library_subject(text: str, call: re.Match[str]) -> bool:
    """Whether this call names a library entry being judged, or this scheduler's own library
    being published.

    Each occurrence is judged by the words around it, never by whose recipe it is in: an
    implementation call elsewhere in the same paragraph is still reported.
    """
    before = text[:call.start()].rsplit("\n\n", 1)[-1]
    if (re.search(r"\b(?:review|audit|retire|rename|consolidate|fold|remove)\s+the\s+"
                  r"(?:catalog|library)\s+(?:entry|util)\s+`$", before, re.IGNORECASE)
            and re.match(r'"?\]?`', text[call.end():])):
        return True
    if (re.search(r"\b(?:right|correct)\s+verdict\s+(?:is|was)\s+`$", before, re.IGNORECASE)
            and f"`{call[1]}`" in before
            and re.search(r"\bowns\s+its\s+subject\b", before, re.IGNORECASE)):
        return True
    command = re.match(r"gu\s+(rsched\s+export|git\s+(?:sync|inspect))\b([^`\n]*)",
                       text[call.start():])
    if not command:
        return False
    args = command[2].strip()
    if re.match(_LIBRARY_REPO, args):
        return True
    if command[1] == "rsched export":
        return False
    # A bare reference to an operation the same text already targets at the library: the
    # bulk-prune check ("look with `gu git inspect`") and the push receipt ("requires `gu git
    # sync`").
    reference = (r"\bbulk\s+prune\b[^`]*\blook with\s+`$"
                 if command[1] == "git inspect" else
                 r"\blanded\s+push\b[^`]*\brequires\s+`$")
    return (not args and re.search(reference, before, re.IGNORECASE) is not None
            and re.search(rf"\bgu\s+{re.escape(command[1])}\s+{_LIBRARY_REPO}", text)
            is not None)
