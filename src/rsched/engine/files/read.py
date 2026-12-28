"""`read_file` — a text file, a directory's listing or a document's conversion, one page at a time.

Nothing is decoded before a stat and an 8 KiB sniff have cleared it, and only the requested page
is ever held in memory: decoding a huge binary whole can bring the host down.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

from rsched.core.bounded import within_seconds
from rsched.engine.loop.run_context import RunContext, resolve_action_path

from . import docread, grounding, phases, readwindow, seals

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

#: The largest text file a read or an edit will open; a larger one is paged with shell or a util.
READ_MAX_BYTES = 8 * 1024 * 1024
#: A NUL byte in this much of the file's head marks it binary.
BINARY_SNIFF_BYTES = 8 * 1024
#: Seconds a directory's listing may take.
LIST_S = 60.0


def sniff(path: Path) -> tuple[int, bytes]:
    """(size, head) from a stat and one bounded read — everything known about a file before a
    byte of it is decoded.
    """
    size = path.stat().st_size
    with path.open("rb") as fh:
        return size, fh.read(BINARY_SNIFF_BYTES)


def is_binary(head: bytes) -> bool:
    """Does this file head mark the file as binary?"""
    return b"\0" in head


def _listing(path: Path) -> list[str]:
    """`_listing_lines` of a directory, or a TimeoutError when it does not answer in LIST_S."""
    lines = within_seconds(LIST_S, lambda expired: list(_listing_lines(path, expired)))
    if lines is None:
        raise TimeoutError(f"the directory did not answer within {LIST_S:.0f} seconds — it may "
                           "lie on a network share that is slow or gone")
    return lines


def _listing_lines(path: Path, expired: Callable[[], bool]) -> Iterator[str]:
    """A directory's content: one line per entry, sorted by name — `dir` / `file` / `link`, a
    file's size in bytes, the name. Stops early once `expired`, when nobody reads it any more.
    """
    with os.scandir(path) as it:
        entries = sorted(it, key=lambda e: e.name)
    for e in entries:
        if expired():
            return
        if e.is_symlink():
            yield f"link {'-':>12}  {e.name} -> {Path(e.path).readlink()}"
        elif e.is_dir(follow_symlinks=False):
            yield f"dir  {'-':>12}  {e.name}/"
        else:
            try:
                size: int | str = e.stat(follow_symlinks=False).st_size
            except OSError:
                size = "?"
            yield f"file {size:>12}  {e.name}"


def _binary_error(size: int) -> str:
    return (f"binary file ({size:,} bytes) — read_file shows text only; "
            "view_image sees an image or PDF, a util or shell handles the rest"
            + grounding.REFUSAL_GROUNDS)


def _refusal(size: int, head: bytes) -> str | None:
    """Why this file must not be decoded, or None: it is binary, or over READ_MAX_BYTES."""
    if is_binary(head):
        return _binary_error(size)
    if size > READ_MAX_BYTES:
        return (f"{size:,} bytes exceeds the read_file cap of {READ_MAX_BYTES:,} "
                "bytes — page it with shell (head / sed -n) or a util instead"
                + grounding.REFUSAL_GROUNDS)
    return None


def _document_error(size: int, kind: str, why: str) -> str:
    """A document whose conversion failed is refused as the binary it is, plus what failed, so
    the run knows the read can work and why it did not this time.
    """
    return (f"{_binary_error(size)}. It is {docread.FORMATS[kind]}, which read_file "
            f"converts to Markdown, and that failed: {why}")


def _read_one(rel_path: str, action: dict, ctx: RunContext) -> dict:
    def refused(size: int, error: str) -> dict:
        # A stat IS a look, so it grounds a later delete, move or overwrite; the `size` key is
        # what `history.seen_paths` recognises such a refusal by on resume.
        ctx.seen_paths.add(str(path))
        return {"path": rel_path, "size": size, "error": error}

    conversion: docread.Conversion | None = None
    try:
        path = resolve_action_path(ctx, rel_path)
        if err := seals.read_gate(ctx, path):
            return {"path": rel_path, "error": err}
        directory = path.is_dir()
        if directory:
            obs, _ = readwindow.page(rel_path, iter(_listing(path)), action)
        else:
            size, head = sniff(path)
            source = path
            if kind := docread.document_kind(path, head):
                done = docread.converted(ctx, path, kind)
                if isinstance(done, str):
                    return refused(size, _document_error(size, kind, done))
                conversion, source = done, done.text
            elif err := _refusal(size, head):
                return refused(size, err)
            with source.open(encoding="utf-8", errors="replace") as fh:
                obs, _ = readwindow.page(rel_path, (line.rstrip("\n") for line in fh), action)
    except OSError as exc:
        return {"path": rel_path, "error": str(exc)}
    ctx.seen_paths.add(str(path))
    phases.note_read(ctx, path)
    if directory:
        obs["directory"] = True
    if conversion is not None:
        obs["converted"] = docread.described(conversion.meta, obs["start_line"], obs["end_line"])
    return obs


def do_read_file(action: dict, ctx: RunContext) -> dict:
    """Read one `path`, or several `paths` in one action with one entry each."""
    if paths := action.get("paths"):
        return {"kind": "read_file", "files": [_read_one(str(p), action, ctx) for p in paths]}
    return {"kind": "read_file", **_read_one(action["path"], action, ctx)}
