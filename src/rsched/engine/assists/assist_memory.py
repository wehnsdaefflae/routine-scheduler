"""`decision-record`'s memory half: a run whose notes have outgrown its notebook.

The note channel (`engine/memory/notes.py`) is cheap on purpose — a `note` rides any action for free
— and `.memory/` is deliberate. The gap between the two is where a routine's own findings go to die:
`state/notes.md` grows without bound while only its last ten lines reach the next run's digest, and
nothing consolidates `.memory/` once its index is longer than a run will read.

PRE-FINISH, not boundary. "Promote your durable notes" is an instruction with somewhere to go
only while the run can still act: at a boundary it competes with the work the run is mid-way
through, and a run that means to consolidate "once this is done" is exactly the run that
finishes without doing it. The finish is the last moment the knowledge is still in context —
the same reason `unclosed-delivered-report` and `rendered-output-unseen` sit here. It costs a
turn, which is why the thresholds below are set where a healthy notebook never reaches them.

WHAT IT READS. Both stores through the engine's own addressing (`run_context.work_dir`, the one
`memops` and `notes` resolve against, so an open task's workspace is read rather than the
routine's dir): `.memory/INDEX.md`, engine-owned at one `- <name>.md: <about>` line per note,
and `state/notes.md`, whose every line carries the `[<run id> · turn N · …]` stamp that
`notes.append_line` writes.

"Since the last consolidation" is the newest `.memory/*.md` mtime — the INDEX line
records a note's `stale_after` and `verified` dates (`engine/memory/notemeta.py`) but never the date
it was WRITTEN, so the file's own mtime is the only available signal. It was checked against the
fleet before being relied on: in 30 of 32 live routines the newest `.memory` mtime postdates the
newest note stamp (the two exceptions have a real backlog), so the proxy orders the two stores the
right way round rather than merely reflecting a checkout.
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import TYPE_CHECKING

from rsched.engine.loop.run_context import work_dir

if TYPE_CHECKING:
    from .assist_predicates import Situation

#: Note lines piled up since the last `.memory/` write that make consolidation worth a turn.
#: Measured over the 32 live routines of this instance: the backlog is 0 in 30
#: of them, 5 in the next (`fau`) and 114 in the one routine with no memory notes at all
#: (`scheduler-improvement-research`, 119 note lines). 40 is eight times the highest healthy
#: value and a fifth of the worst, so a routine that consolidates at all never sees this line.
NOTE_BACKLOG = 40
#: Index entries past which the catalog itself needs merging — the figure the design decided
#: (D260). The same fleet: median 9, p75 23, p90 35, max 106; > 25 selects the 5 routines whose
#: index no run reads to the end (106, 70, 56, 35, 29) and leaves the other 27 alone.
INDEX_BOUND = 25

#: Every `state/notes.md` line starts with the stamp `notes.append_line` writes.
_STAMP = re.compile(r"^- \[(\d{8}-\d{6})\b")


def _index_entries(mem_dir: Path) -> int:
    """How many notes `.memory/INDEX.md` catalogs — one line per note, engine-owned."""
    try:
        text = (mem_dir / "INDEX.md").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0
    return sum(1 for line in text.splitlines() if line.startswith("- "))


def _last_consolidation(mem_dir: Path) -> float | None:
    """When a note was last written — the newest `.memory/*.md` mtime as epoch seconds, or None
    for an empty notebook, where every note line counts as unconsolidated.
    """
    newest: float | None = None
    try:
        stamps = [path.stat().st_mtime for path in mem_dir.glob("*.md")]
    except OSError:
        return None
    for mtime in stamps:
        newest = mtime if newest is None or mtime > newest else newest
    return newest


def _backlog(notes: Path, since: float | None) -> int:
    """Stamped note lines written after `since` (all of them when the notebook is empty).

    Both sides are epoch seconds: a run id is LOCAL wall clock (`ids.run_id`) and an mtime is
    absolute, so the stamp is read back through the local zone the daemon stamped it in —
    which is also what keeps `datetime` and its timezone-naive traps out of this module.
    """
    try:
        text = notes.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0
    count = 0
    for line in text.splitlines():
        found = _STAMP.match(line)
        if not found:
            continue
        if since is None:
            count += 1
            continue
        try:
            when = time.mktime(time.strptime(found.group(1), "%Y%m%d-%H%M%S"))
        except (ValueError, OverflowError):
            continue        # a hand-edited stamp is not evidence either way
        if when > since:
            count += 1
    return count


def notes_outgrew_memory(s: Situation) -> bool:
    """This run's notes have piled up unconsolidated, or its memory index has outgrown a read.

    A run that has ALREADY written a note this run is left alone — it did the thing the line
    asks for, and nagging it would train the layer away. `loop.turn_records` is the source
    because it survives compaction and records each action's kind (`engine/context/compaction.py`),
    the same seam `_file_writes` reads in the registry.
    """
    records = getattr(s.loop, "turn_records", []) or []
    if any(r.get("kind") == "memory_write" for r in records):
        return False
    try:
        root = work_dir(s.ctx)
    except (AttributeError, TypeError):
        return False
    mem_dir = root / ".memory"
    if _index_entries(mem_dir) > INDEX_BOUND:
        return True
    return _backlog(root / "state" / "notes.md", _last_consolidation(mem_dir)) >= NOTE_BACKLOG
