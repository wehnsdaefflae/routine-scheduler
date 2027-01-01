"""`.memory/INDEX.md` — one `- <name>.md: <about>` line per note, owned by the engine.

A note's expiry (`stale_after`) and provenance (`verified`) are markers on that same line,
` · `-separated and parsed back here, so there is no second store to drift. ONE line per note is
the invariant every update relies on: an entry is found by its prefix.

The line states the DATE a note goes stale; the digest renders the verdict on the day it is true,
under its own heading.
"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

from rsched.core.paths import atomic_write
from rsched.engine.prompt import digesttail
from rsched.runs.finishline import today

FILE = "INDEX.md"

#: The metadata fields, in the order they render on the line.
FIELDS = ("stale_after", "verified")

_STALE_RE = re.compile(r" · stale after (\d{4}-\d{2}-\d{2})(?= · |$)")
_VERIFIED_RE = re.compile(r" · ([a-z][a-z0-9._-]*)-verified (\d{4}-\d{2}-\d{2})(?= · |$)")
#: One rendered marker at the END of a line — what `about_of` strips back off.
_MARK_RE = re.compile(r" · (?:stale after \d{4}-\d{2}-\d{2}"
                      r"|[a-z][a-z0-9._-]*-verified \d{4}-\d{2}-\d{2})$")

#: The names a run reaches the INDEX by. The digest's pointer is rendered as a FILENAME, so
#: `memory_read` accepts it as one.
INDEX_NAMES = frozenset({"index", "index.md"})

#: How many lines the digest shows before pointing at the file.
INDEX_SHOWN_MAX = 60

#: The digest heading the stale notes are listed under.
STALE_HEADING = (".memory/ notes PAST THEIR stale_after (the run that wrote each named the date "
                 "it stops being trustworthy — re-check it against the live thing and revise "
                 "the note, or delete it; do not rely on it as it stands):")


def is_index_name(name: str) -> bool:
    """Is this name asking for the INDEX rather than for a note?"""
    return str(name).strip().casefold() in INDEX_NAMES


def topics(mem_dir: Path) -> list[str]:
    """The names of the notes in `mem_dir`, sorted; empty when there is no notebook."""
    return sorted(p.stem for p in mem_dir.glob("*.md") if p.name != FILE)


def entry(mem_dir: Path, name: str) -> tuple[str, dict]:
    """`(about, metadata)` for one note's line — `("", {})` when the notebook has no line for it.

    The one public way to read a single entry back: a note COPIED into another notebook must
    arrive with the subject and freshness its own line stated, or its new INDEX says nothing
    about what it holds.
    """
    line = _without(mem_dir, name)[1]
    return (about_of(line), meta_of(line)) if line else ("", {})


def upsert(mem_dir: Path, name: str, about: str | None, meta: dict | None = None) -> None:
    """Write `name`'s line, in the same operation as the note itself so the catalogue cannot
    drift. An existing line keeps whatever this call does not state: its `about` when `about`
    is None, and each metadata field absent from `meta`.
    """
    kept, previous = _without(mem_dir, name)
    if about is None and previous:
        about = about_of(previous)
    if about is not None:
        merged = {**meta_of(previous), **(meta or {})}
        kept.append(f"- {name}.md: {' '.join(about.split())}{index_suffix(merged)}")
    _write(mem_dir, kept)


def remove(mem_dir: Path, name: str) -> None:
    """Take `name`'s line out."""
    _write(mem_dir, _without(mem_dir, name)[0])


def _without(mem_dir: Path, name: str) -> tuple[list[str], str]:
    """`(every line but this note's, this note's line or "")`."""
    path = mem_dir / FILE
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    prefix = f"- {name}.md:"
    return ([ln for ln in lines if not ln.startswith(prefix)],
            next((ln for ln in lines if ln.startswith(prefix)), ""))


def _write(mem_dir: Path, lines: list[str]) -> None:
    atomic_write(mem_dir / FILE, "\n".join(lines) + ("\n" if lines else ""))


def verified_mark(verified: dict) -> str:
    """`operator-verified <date>` — who checked the note, and when."""
    by = str(verified["by"])
    who = by if by == "run" else by.split(":", 1)[1]
    return f"{who}-verified {verified['at']}"


def index_suffix(meta: dict | None) -> str:
    """The markers a line ends on — "" for a note carrying no metadata."""
    marks = []
    if stale := (meta or {}).get("stale_after"):
        marks.append(f"stale after {stale}")
    if verified := (meta or {}).get("verified"):
        marks.append(verified_mark(verified))
    return "".join(f" · {mark}" for mark in marks)


def about_of(line: str) -> str:
    """The `about` a line states, its rendered markers stripped back off."""
    body = line.split(":", 1)[1].strip() if ":" in line else ""
    while (shorter := _MARK_RE.sub("", body)) != body:
        body = shorter
    return body


def meta_of(line: str) -> dict:
    """The metadata a line carries, read back off its rendered markers."""
    out: dict = {}
    if found := _STALE_RE.search(line):
        out["stale_after"] = found.group(1)
    if found := _VERIFIED_RE.search(line):
        who = found.group(1)
        out["verified"] = {"by": "run" if who == "run" else f"human:{who}",
                           "at": found.group(2)}
    return out


def partition_stale(lines: list[str],
                    on: dt.date | None = None) -> tuple[list[str], list[str]]:
    """The lines still inside their `stale_after`, and those past it — order preserved. A note
    without the field is never stale.
    """
    on = on or today()
    fresh: list[str] = []
    stale: list[str] = []
    for line in lines:
        date = meta_of(line).get("stale_after", "")
        past = bool(date) and dt.date.fromisoformat(date) < on
        (stale if past else fresh).append(line)
    return fresh, stale


def digest_blocks(index_text: str) -> list[str]:
    """The state digest's `.memory/` parts: the notes to consult, then the stale ones."""
    fresh, stale = partition_stale(index_text.strip().splitlines())
    blocks = []
    if fresh:
        # Name the ACTION, not the path: `read_file` refuses every `.memory/` path.
        more = (f"\n[... `memory_read name=index` reads .memory/INDEX.md, "
                f"the full {len(fresh)} lines]"
                if len(fresh) > INDEX_SHOWN_MAX else "")
        # Bounded in CHARACTERS as well as lines: each line is a whole `about` sentence. The
        # order is a catalogue's, not a history's, so the clip takes the tail.
        shown = digesttail.clip("\n".join(fresh[:INDEX_SHOWN_MAX]),
                                read_with=".memory/INDEX.md (`memory_read name=index`)")
        blocks.append(".memory/ index (notes from earlier work — memory_read the relevant "
                      "topic before re-discovering anything):\n"
                      + shown + ("" if shown.endswith("]") else more))
    if stale:
        since = "\n".join(_STALE_RE.sub(lambda m: f" · stale since {m.group(1)}", line)
                          for line in stale)
        blocks.append(f"{STALE_HEADING}\n{since}")
    return blocks
