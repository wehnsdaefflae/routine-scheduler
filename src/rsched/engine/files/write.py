"""`write_file` and `edit_file` — a file written whole or appended to, or one anchor replaced.

Both pass the same gates: the seals, then the content gates (a structured file keeps parsing, a
recipe names no tool). A whole-file overwrite outside the own dir must also be grounded; an edit
is grounded by its verbatim anchor. Every replacement is atomic and keeps the file's mode, so a
concurrent reader or a git commit never sees a torn write.
"""

from __future__ import annotations

import difflib
import json
from pathlib import Path

from rsched.core.paths import atomic_write
from rsched.engine.loop.run_context import RunContext, resolve_action_path

from . import fileformat, grounding, phases, read, recipeprose, seals


def _serialized(content: object, *, append: bool) -> str:
    """Structured content as JSON. An APPENDED value is a RECORD, so it is one compact line: a
    JSONL ledger stays one object per line.
    """
    return json.dumps(content, indent=None if append else 2, ensure_ascii=False) + "\n"


def _content_refusal(path: Path, body: str) -> str | None:
    """Why this whole-file body may not replace what is on disk, or None. The old text is read
    only for a file one of the two gates judges.
    """
    exists = path.is_file()
    recipe = recipeprose.is_recipe(path)
    if not recipe and not (exists and fileformat.checks(path)):
        return None
    before = path.read_text(encoding="utf-8", errors="replace") if exists else ""
    if recipe:
        return recipeprose.refusal(path, before, body)
    return fileformat.check_after(path, before, body)


def do_write_file(action: dict, ctx: RunContext) -> dict:
    """Write `content` to `path`, whole or appended. `bytes` is the payload, `size` the file's
    total after it, `terminated` says the record separator was supplied, `unparsed` that the
    body does not parse as its format should.
    """
    def refused(error: str) -> dict:
        return {"kind": "write_file", "path": action["path"], "error": error}

    append = bool(action.get("append"))
    content = action["content"]
    terminated = False
    try:
        path = resolve_action_path(ctx, action["path"], write=True)
        if err := seals.write_gate(ctx, path):
            return refused(err)
        if not append and (err := grounding.unseen_overwrite(ctx, path)):
            return refused(err)
        path.parent.mkdir(parents=True, exist_ok=True)
        data = content if isinstance(content, str) else _serialized(content, append=append)
        if append:
            # An unterminated body would EXTEND the previous record of a record-per-line file;
            # prose files stay byte-faithful.
            if data and not data.endswith("\n") and fileformat.record_per_line(path):
                data += "\n"
                terminated = True
            with path.open("a", encoding="utf-8") as fh:
                fh.write(data)
        else:
            # content the engine serialized parses by construction
            if isinstance(content, str) and (err := _content_refusal(path, data)):
                return refused(err)
            atomic_write(path, data, mode=path.stat().st_mode & 0o7777 if path.exists() else None)
        ctx.seen_paths.add(str(path))   # written = seen: a rewrite of own output is grounded
        phases.note_written(ctx, path)
        size = path.stat().st_size
    except OSError as exc:
        return refused(str(exc))
    return {"kind": "write_file", "path": action["path"], "bytes": len(data.encode("utf-8")),
            "append": append, "size": size,
            **({"terminated": True} if terminated else {}),
            **fileformat.unparsed(path, data)}


def _nearest_anchor_hint(text: str, anchor: str) -> str:
    """The closest ACTUAL line to an anchor that did not match, via repr(), so a near-miss on an
    invisible or ambiguous character is diagnosable at a glance. Empty when nothing is close.
    """
    first = anchor.splitlines()[0].strip() if anchor.strip() else ""
    if not first:
        return ""
    lines = text.splitlines()
    match = difflib.get_close_matches(first, [ln.strip() for ln in lines], n=1, cutoff=0.7)
    if not match:
        return ""
    actual = next((ln for ln in lines if ln.strip() == match[0]), match[0])
    return (f". Closest line in the file is {actual!r} — note any character that differs from "
            "your anchor (a non-ASCII dash, NBSP, tab vs spaces, or trailing whitespace); "
            "repr() shows the true bytes to copy.")


def _edit_source(path: Path) -> tuple[str, str]:
    """(the file's text, "") — or ("", why edit_file will not take it).

    It refuses what read_file refuses, before any decode, and a file that is not UTF-8 too:
    writing back a lossy decode would corrupt every byte it could not read.
    """
    size, head = read.sniff(path)
    binary = read.is_binary(head)
    if binary or size > read.READ_MAX_BYTES:
        what = ("a binary file" if binary
                else f"{size:,} bytes, over the {read.READ_MAX_BYTES:,} cap")
        return "", (f"{what} — edit_file rewrites UTF-8 text in place; change this one with "
                    "shell or a util instead")
    try:
        return path.read_text(encoding="utf-8"), ""
    except UnicodeDecodeError as exc:
        return "", (f"not UTF-8 text ({exc.reason} at byte {exc.start}) — edit_file rewrites "
                    "UTF-8 text in place and will not re-encode this file; change it with "
                    "shell or a util instead")


def do_edit_file(action: dict, ctx: RunContext) -> dict:
    """Replace a verbatim `anchor` in place — its one occurrence, or every one with `all` — so a
    revision costs the diff and not the document.
    """
    def refused(error: str) -> dict:
        return {"kind": "edit_file", "path": action["path"], "error": error}

    try:
        path = resolve_action_path(ctx, action["path"], write=True)
        if err := seals.write_gate(ctx, path):
            return refused(err)
        if not path.is_file():
            return refused("file does not exist — create it with write_file")
        text, err = _edit_source(path)
        if err:
            return refused(err)
        anchor = str(action["anchor"])
        count = text.count(anchor)
        if count == 0:
            return refused("anchor not found in the file — copy it VERBATIM from a "
                           "read_file observation (whitespace and line breaks included)"
                           + _nearest_anchor_hint(text, anchor))
        if count > 1 and not action.get("all"):
            return refused(f"anchor appears {count} times — extend it until it is unique, "
                           "or set all: true to replace every occurrence")
        # without `all` the anchor is unique by here, so "every occurrence" is the one meant
        new_text = text.replace(anchor, str(action.get("replacement") or ""))
        if err := (fileformat.check_after(path, text, new_text)
                   or recipeprose.refusal(path, text, new_text)):
            return refused(err)
        atomic_write(path, new_text, mode=path.stat().st_mode & 0o7777)
        ctx.seen_paths.add(str(path))
        phases.note_written(ctx, path)
    except OSError as exc:
        return refused(str(exc))
    return {"kind": "edit_file", "path": action["path"], "replacements": count,
            "bytes": len(new_text.encode("utf-8"))}
