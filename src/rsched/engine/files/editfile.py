"""`edit_file` — anchor-replace in place, so a revision costs the diff and not the document.

The write_file counterpart for touching a few lines of a large file, and the half of the
file-shaped actions that is read and changed on its own: what an anchor must be, how a
near-miss is diagnosed, and which files an in-place rewrite will not take. The path gates it
shares with every file-shaped action — the seals, the grounding rule, the read depth — stay in
`fileops`, which is where the gate itself lives; the content gates it runs before the write
are each their own module (`fileformat` for a format that must keep parsing, `recipeprose`
for a recipe that may not name a tool).

Split out of `fileops` when that file reached its size bar: an anchored edit answers for
nothing a read or a whole-file write answers for, and its three symbols were changed together
and apart from the rest every time.
"""

from __future__ import annotations

import difflib
from pathlib import Path

from rsched.engine.loop.run_context import RunContext, resolve_action_path

from . import fileformat, fileops, recipeprose
from .fileops import _note_recorded_phase, _sniff, _write_gate


def _nearest_anchor_hint(text: str, anchor: str) -> str:
    """When an anchor doesn't match, show the closest ACTUAL line via repr(), so a near-miss on
    an invisible or ambiguous character is diagnosable at a glance. Empty when nothing is close.
    """
    first = anchor.splitlines()[0].strip() if anchor.strip() else ""
    if not first:
        return ""
    lines = text.splitlines()
    match = difflib.get_close_matches(first, [ln.strip() for ln in lines], n=1, cutoff=0.7)
    if not match:
        return ""
    # the raw line whose stripped form matched — show it verbatim via repr()
    actual = next((ln for ln in lines if ln.strip() == match[0]), match[0])
    return (f". Closest line in the file is {actual!r} — note any character that differs from "
            "your anchor (a non-ASCII dash, NBSP, tab vs spaces, or trailing whitespace); "
            "repr() shows the true bytes to copy.")


def _edit_source(path: Path) -> tuple[str, str]:
    """(the file's text, "") — or ("", why edit_file will not take it).

    An edit holds the whole text and its replaced copy, so it refuses the two files read_file
    refuses — a binary one and one over `fileops.READ_MAX_BYTES` — from the same stat and
    sniff, before any decode. A file that is not UTF-8 is refused too, never decoded lossily:
    writing back an `errors="replace"` decode would corrupt every byte it could not read.
    """
    # Read through the module, never bound at import: the cap is ONE live value both halves
    # must honour, and a `from … import READ_MAX_BYTES` here froze it at import time — which
    # is invisible in production and shows up as the read and edit halves disagreeing the
    # moment anything changes it.
    cap = fileops.READ_MAX_BYTES
    size, binary = _sniff(path)
    if binary or size > cap:
        what = "a binary file" if binary else f"{size:,} bytes, over the {cap:,} cap"
        return "", (f"{what} — edit_file rewrites UTF-8 text in place; change this one with "
                    "shell or a util instead")
    try:
        return path.read_text(encoding="utf-8"), ""
    except UnicodeDecodeError as exc:
        return "", (f"not UTF-8 text ({exc.reason} at byte {exc.start}) — edit_file rewrites "
                    "UTF-8 text in place and will not re-encode this file; change it with "
                    "shell or a util instead")


def do_edit_file(action: dict, ctx: RunContext) -> dict:  # noqa: PLR0911 — gate ladder: every refusal is its own teaching exit
    """Anchor-replace in place — revisions cost the diff, not the whole document (the
    write_file counterpart for touching a few lines of a large file).
    """
    from rsched.core.paths import atomic_write

    try:
        path = resolve_action_path(ctx, action["path"], write=True)
        if err := _write_gate(ctx, path):
            return {"kind": "edit_file", "path": action["path"], "error": err}
        if not path.is_file():
            return {"kind": "edit_file", "path": action["path"],
                    "error": "file does not exist — create it with write_file"}
        text, refused = _edit_source(path)
        if refused:
            return {"kind": "edit_file", "path": action["path"], "error": refused}
        anchor = str(action["anchor"])
        replacement = str(action.get("replacement") or "")
        count = text.count(anchor)
        if count == 0:
            return {"kind": "edit_file", "path": action["path"],
                    "error": "anchor not found in the file — copy it VERBATIM from a "
                             "read_file observation (whitespace and line breaks included)"
                             + _nearest_anchor_hint(text, anchor)}
        if count > 1 and not action.get("all"):
            return {"kind": "edit_file", "path": action["path"],
                    "error": f"anchor appears {count} times — extend it until it is unique, "
                             "or set all: true to replace every occurrence"}
        new_text = text.replace(anchor, replacement) if action.get("all") \
            else text.replace(anchor, replacement, 1)
        # A structured file may not stop parsing because of an edit — refuse before the write.
        if err := fileformat.check_after(path, text, new_text):
            return {"kind": "edit_file", "path": action["path"], "error": err}
        # And a recipe may not name a tool: the same shape, over the document's own prose.
        if err := recipeprose.refusal(path, text, new_text):
            return {"kind": "edit_file", "path": action["path"], "error": err}
        # Atomic + mode-preserving, as in do_write_file.
        atomic_write(path, new_text, mode=path.stat().st_mode & 0o7777)
        ctx.seen_paths.add(str(path))   # an anchored edit is grounded by its verbatim anchor
        _note_recorded_phase(ctx, path)   # a cursor patched in place counts too
    except (OSError, PermissionError) as exc:
        return {"kind": "edit_file", "path": action["path"], "error": str(exc)}
    return {"kind": "edit_file", "path": action["path"],
            "replacements": count if action.get("all") else 1,
            "bytes": len(new_text.encode("utf-8"))}
