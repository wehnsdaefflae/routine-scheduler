"""Whether a whole-content `memory_write` CREATES its note — the one write form the action alone
cannot say, stamped as the `creates` mark so `canon` renders `mode=create` for it.

`canon` must stay a pure function of the action: a hold is re-rendered AFTER its action ran, when
the note exists, and archived turns are replayed long after the disk changed — a rendering that
read the disk would arm a hold on one string and clear it on another. So the fact is read ONCE,
at the judge seam, travels on the action (`eventmarks`), is recorded as an event key, and
`restored` puts it back on a replayed payload.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rsched.engine.loop.run_context import work_dir

from . import eventmarks

#: The event key carrying the fact — named for what it says about the write, not for the kind.
CREATES_KEY = "creates"

#: The `mode=` a creating write renders as, beside `replace` / `edit` / `delete` / `install`.
CREATE_MODE = "create"


def creates(action: dict, work: Path | None) -> bool:
    """Does this action CREATE its target rather than replace or edit one?

    False for every action that is not a whole-content `memory_write`, and false when the
    working directory is unknown — the stamp claims a fact, so a reading nobody made is not one.
    """
    if str(action.get("kind") or "") != "memory_write" or work is None:
        return False
    if action.get("delete") or action.get("anchor") is not None:
        return False
    if action.get("content") is None:
        return False
    name = str(action.get("name") or "")
    return bool(name) and not _note_path(work, name).exists()


def _note_path(work: Path, name: str) -> Path:
    """Where the notebook keeps a note, from the same working directory — so the stamp and the
    write never read different directories.
    """
    return work / ".memory" / f"{name}.md"


def stamp(action: dict, ctx: Any) -> dict:
    """`action` marked as creating its target when it does, else `action` unchanged.

    Best-effort: a context without a routine dir, or a note path the disk cannot answer for (a
    name too long to be a file), leaves the action unstamped and its rendering `mode=replace`.
    """
    try:
        creating = creates(action, work_dir(ctx))   # a lighter context stand-in carries it too
    except (AttributeError, OSError, TypeError):
        return action
    return eventmarks.mark(action, **{CREATES_KEY: True}) if creating else action


def is_stamped(action: dict) -> bool:
    """Whether `action` carries the mark — what `canon` reads instead of the disk."""
    return bool(eventmarks.of(action).get(CREATES_KEY))


def restored(event: dict) -> dict:
    """The action of one `assistant_action` EVENT, with its stamp — what a replay consumer reads
    instead of the raw payload, so a replayed turn renders the string the live turn rendered.

    Not for a consumer that compares a recorded turn against a FRESH model action: a stamp on
    one side only would make every note creation read as a changed decision.
    """
    payload = event.get("payload")
    payload = payload if isinstance(payload, dict) else {}
    return eventmarks.mark(payload, **{CREATES_KEY: True}) if event.get(CREATES_KEY) else payload
