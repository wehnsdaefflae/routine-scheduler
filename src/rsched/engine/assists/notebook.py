"""Has a routine's note file outgrown its memory notebook?

`state/notes.md` is cheap to write and only its tail reaches the next run; `.memory/` is
deliberate. What is never promoted from one to the other is lost. "Since the last consolidation"
is the newest `.memory/*.md` mtime: the index records a note's dates of validity, never the date it
was WRITTEN, so the file's own mtime is the only signal there is.
"""

from __future__ import annotations

import re
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

#: Note lines piled up since the last `.memory/` write that make consolidation worth a turn —
#: set well above what a routine that consolidates at all ever accumulates.
NOTE_BACKLOG = 40
#: Index entries past which the catalog itself needs merging: longer than a run reads to the end.
INDEX_BOUND = 25

#: Every `state/notes.md` line starts with the stamp `notes.append_line` writes.
_STAMP = re.compile(r"^- \[(\d{8}-\d{6})\b")


def outgrown(root: Path) -> bool:
    """Under this working dir, have notes piled up unconsolidated or has the index outgrown a
    read? A missing store is not a fire.
    """
    mem_dir = root / ".memory"
    return (_index_entries(mem_dir) > INDEX_BOUND
            or _backlog(root / "state" / "notes.md", _last_consolidation(mem_dir)) >= NOTE_BACKLOG)


def _lines(path: Path) -> list[str]:
    try:
        return path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []


def _index_entries(mem_dir: Path) -> int:
    """How many notes `.memory/INDEX.md` catalogs — one line per note, engine-owned."""
    return sum(1 for line in _lines(mem_dir / "INDEX.md") if line.startswith("- "))


def _last_consolidation(mem_dir: Path) -> float | None:
    """When a note was last written, as epoch seconds; None for an empty notebook."""
    try:
        return max((path.stat().st_mtime for path in mem_dir.glob("*.md")), default=None)
    except OSError:
        return None


def _backlog(notes: Path, since: float | None) -> int:
    """Stamped note lines written after `since`; all of them when the notebook is empty."""
    stamps = [found.group(1) for line in _lines(notes) if (found := _STAMP.match(line))]
    if since is None:
        return len(stamps)
    return sum(1 for stamp in stamps if (when := _epoch(stamp)) is not None and when > since)


def _epoch(stamp: str) -> float | None:
    """A run id's moment. It is LOCAL wall clock, so it is read back through the local zone the
    daemon stamped it in. A hand-edited stamp is not evidence either way.
    """
    try:
        return time.mktime(time.strptime(stamp, "%Y%m%d-%H%M%S"))
    except (ValueError, OverflowError):
        return None
