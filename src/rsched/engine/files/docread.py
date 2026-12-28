"""A DOCUMENT behind read_file: a PDF or Office file becomes cached Markdown, paged like text.

The library's `doc-read` util converts it, as the ENGINE's call inside the run's own jail: no
secret, offline, and only a summary on stdout, so neither the document nor its conversion is ever
held as one string. The conversion is cached by the sha256 of the file's bytes under `CACHE_DIR`,
engine-owned and read-only for the run. A failed conversion is never cached, so the next read
tries again.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from rsched.core.paths import atomic_write_json, ensure_gitignored, read_json
from rsched.engine.loop.run_context import work_dir
from rsched.execution import exchange, utils_run
from rsched.sandbox import sandbox, sealednames
from rsched.utils import calltree, library

if TYPE_CHECKING:
    from rsched.engine.loop.run_context import RunContext

DOC_UTIL = "doc-read"
CACHE_DIR = sealednames.DOC_CACHE_DIR
#: What bounds a conversion in place of read_file's byte cap: the pages converted, and the clock.
MAX_PAGES = 200
CONVERT_TIMEOUT_S = 300
#: Conversions kept, the most recently read ones.
KEEP_DOCS = 32
#: The formats `document_kind` names, as the observation says them.
FORMATS = {"pdf": "a PDF", "docx": "a Word document", "pptx": "a PowerPoint deck",
           "xlsx": "an Excel workbook"}
_OOXML_PARTS = {"word/": "docx", "ppt/": "pptx", "xl/": "xlsx"}
_HASH_CHUNK = 1024 * 1024


def document_kind(path: Path, head: bytes) -> str | None:
    """`pdf` / `docx` / `pptx` / `xlsx` from the file's first bytes (`head`), never its name — or
    None. A zip is opened only to list its central directory, which decompresses nothing. The
    util carries its own copy, held to this one by tests/engine/files/test_docread.py.
    """
    if head.startswith(b"%PDF-"):
        return "pdf"
    if not head.startswith(b"PK\x03\x04"):
        return None
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
    except (zipfile.BadZipFile, OSError, ValueError, EOFError):
        return None
    if "[Content_Types].xml" not in names:
        return None
    return next((kind for prefix, kind in _OOXML_PARTS.items()
                 if any(n.startswith(prefix) for n in names)), None)


@dataclass(frozen=True, slots=True)
class Conversion:
    """A converted document: the Markdown file read_file pages and the util's summary of it."""

    text: Path
    meta: dict


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(_HASH_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def _run_util(ctx: RunContext, src: Path, out: Path) -> tuple[int, str, str]:
    """The one util call: `doc-read SRC --out OUT --max-pages N --json`, in the run's jail."""
    home = ctx.server.libraries_home
    return utils_run.run_util(
        home, DOC_UTIL, [str(src), "--out", str(out), "--max-pages", str(MAX_PAGES), "--json"],
        timeout=CONVERT_TIMEOUT_S, policy=sandbox.policy_for_ctx(ctx),
        withhold_secrets=calltree.util_needs(home, DOC_UTIL).secrets, offline=True,
        cwd=work_dir(ctx), aborted=ctx.aborted)


def _store(part: Path, text: Path) -> None:
    """Move the util's Markdown from the exchange folder into the cache, which is sealed against
    the run's commands. Copied under a dot-name, then renamed INSIDE the cache (a rename across
    filesystems fails), so a reader sees the whole conversion or no file. A link in its place is
    an error: the engine would copy a file the run may not read.
    """
    fd, tmp_name = tempfile.mkstemp(dir=text.parent, prefix=f".{text.name}.", suffix=".part")
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(os.open(part, os.O_RDONLY | os.O_NOFOLLOW), "rb") as converted_text, \
                tmp.open("wb") as cached:
            shutil.copyfileobj(converted_text, cached)
        tmp.replace(text)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def _summary(out: str) -> dict | None:
    """The util's JSON summary, or None when it printed something else."""
    try:
        meta = json.loads(out)
    except (json.JSONDecodeError, TypeError):
        return None
    return meta if isinstance(meta, dict) and meta.get("format") in FORMATS else None


def _prune(base: Path) -> None:
    """Keep the KEEP_DOCS most recently READ conversions (a hit refreshes its mtime), and drop
    the dotfile a killed conversion left behind. Best effort.
    """
    stale = time.time() - 2 * CONVERT_TIMEOUT_S
    try:
        docs = sorted(base.glob("*.md"), key=lambda p: p.stat().st_mtime_ns)
        for old in docs[:-KEEP_DOCS]:
            old.unlink(missing_ok=True)
            old.with_suffix(".json").unlink(missing_ok=True)
        for leftover in base.glob(".*"):
            if leftover.is_file() and leftover.stat().st_mtime < stale:
                leftover.unlink(missing_ok=True)
    except OSError:
        return


def converted(ctx: RunContext, path: Path, kind: str) -> Conversion | str:
    """The document at `path` as Markdown on disk — from the cache, or converted now — or WHY
    it could not be (a sentence the refusal carries). Never raises for a file problem.
    """
    try:
        digest = _sha256(path)
    except OSError as exc:
        return f"it could not be read to convert it: {exc}"
    base = ctx.routine.dir / CACHE_DIR
    text, meta_file = base / f"{digest}.md", base / f"{digest}.json"
    meta = read_json(meta_file)
    if isinstance(meta, dict) and text.is_file():
        try:
            os.utime(text)                      # recently read: the last one pruned
        except OSError:
            pass
        return Conversion(text, meta)
    if not library.exists(ctx.server.libraries_home, DOC_UTIL):
        return f"the `{DOC_UTIL}` util that converts {FORMATS[kind]} is not installed"
    try:
        ensure_gitignored(ctx.routine.dir, CACHE_DIR,
                          "documents read_file converted to Markdown (engine-owned, pruned)")
        base.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return f"the conversion cache could not be prepared: {exc}"
    try:
        with exchange.folder(ctx.routine.dir, "document") as drop:
            return _convert(ctx, path, drop / f"{digest}.md", text)
    except OSError as exc:
        return f"the converted text could not be stored: {exc}"
    finally:
        _prune(base)


def _convert(ctx: RunContext, path: Path, part: Path, text: Path) -> Conversion | str:
    """Convert `path` to `part`, and move it to `text` with its summary beside it."""
    code, out, err = _run_util(ctx, path, part)
    summary = _summary(out) if code == 0 else None
    if summary is None:
        said = " ".join((err or out or "").split())[-600:]
        return (f"the {DOC_UTIL} util failed (exit {code}): {said or 'no output'}"
                if code != 0 else f"the {DOC_UTIL} util returned no summary: {said}")
    _store(part, text)
    # the util named the path it was given; the summary names where the text lives
    atomic_write_json(text.with_suffix(".json"), {**summary, "out": str(text)})
    return Conversion(text, summary)


def _window_pages(page_lines: list, start: int, end: int) -> list[int] | None:
    """[first, last] PDF page the lines [start, end] of the converted text belong to."""
    starts = sorted((int(line), int(page)) for page, line in page_lines)
    inside = [page for line, page in starts if line <= end]
    if not inside or start > end:
        return None
    first = max((page for line, page in starts if line <= start), default=inside[0])
    return [first, inside[-1]]


def described(meta: dict, start: int, end: int) -> dict:
    """What the observation says about a conversion — the format, and for a PDF the pages
    converted, the pages lines [start, end] lie on, the cut and the pages with no text layer.
    """
    out: dict = {"from": meta["format"]}
    if meta["format"] != "pdf":
        return out
    try:
        pages = [int(p) for p in meta["pages"]]
        out.update(pages=pages, pages_total=int(meta["pages_total"]),
                   capped=bool(meta.get("capped")),
                   no_text_layer=[int(p) for p in meta.get("no_text_layer") or []])
        if window := _window_pages(meta.get("page_lines") or [], start, end):
            out["window_pages"] = window
    except (KeyError, TypeError, ValueError):
        return {"from": "pdf"}
    return out


def _ranges(pages: list[int], limit: int = 12) -> str:
    """`5, 9, 31-60, 88` — consecutive pages folded, at most `limit` runs named."""
    runs: list[list[int]] = []
    for p in sorted(pages):
        if runs and p == runs[-1][1] + 1:
            runs[-1][1] = p
        else:
            runs.append([p, p])
    shown = [f"{a}" if a == b else f"{a}-{b}" for a, b in runs[:limit]]
    more = f", … ({len(runs) - limit} more runs)" if len(runs) > limit else ""
    return ", ".join(shown) + more


def clause(c: dict) -> str:
    """A `described` conversion as the observation's head says it."""
    out = f"converted from {FORMATS[c['from']]} to Markdown (layout approximated)"
    if "pages" not in c:
        return out
    first, last = c["pages"]
    total = c["pages_total"]
    out += f", pages {first}-{last} of {total}"
    if window := c.get("window_pages"):
        out += f", this window pages {window[0]}-{window[1]}"
    if c.get("capped"):
        out += (f"; pages {last + 1}-{total} NOT converted — one read converts at most "
                f"{MAX_PAGES} pages; the {DOC_UTIL} util converts any window (--pages "
                f"{last + 1}-{min(last + MAX_PAGES, total)} --out <file>, then read_file that "
                "file)")
    if blind := c.get("no_text_layer"):
        out += (f"; {len(blind)} page(s) have NO TEXT LAYER (scanned images, not "
                f"transcribed): {_ranges(blind)} — view_image sees them, the {DOC_UTIL} "
                "util's --ocr transcribes them")
    return out
