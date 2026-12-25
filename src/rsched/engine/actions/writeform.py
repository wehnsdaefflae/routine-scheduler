"""Whether a modal write CREATES its target — the fact `canon` cannot derive (D342).

`memory_write` with `content` REPLACES a whole note and never appends, which is how two routines
lost mature notes, one of 418 lines, recovered only from git. A shared reminder guards exactly
that, and its regex can only match what `actionbrief.canon` renders — but `canon` is a pure
function of the action dict, so nothing in it can know whether `.memory/<name>.md` exists. The
row therefore holds on a FIRST CREATION too, where `content` can destroy nothing: measured
across three censuses, 23 of 26 holds were labelled by the routines themselves as cases where the
caution could not apply, about seven interrupts a day across the instance.

`canon` MUST NOT read the disk, and that is not a preference:

* `hold.rearm` re-renders an action AFTER it ran, when the note now EXISTS. The hold would be
  keyed on one string and cleared on another, so the key would never clear and a SECOND
  whole-note write in the same run would go UNHELD — inverting the protection.
* `canon` is replayed over archived turns (gatereplay, hold.rebuild, notes, replyactions), long
  after the file's existence has changed. One turn would render two different strings over time.

So the fact is stamped ONCE, at the single seam every action passes through
(`models/judge.judge`), and travels with that action — the house's own precedent,
`kindaliases.Spelled`. An attribute alone does not survive, because the transcript records
`screened_action(action)`, a plain dict copy; so it is also recorded as an EVENT key, and
`restore` puts it back on a replayed payload. Payload keys stay the model's own: what is
recorded, replayed to the model and sent back is the action it actually wrote.

One place it is deliberately NOT restored: `rulereplay` compares a recorded turn against a
FRESH model action, and a stamp on one side only would make every note creation read as a
changed decision.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

#: The event key (and the attribute) carrying the fact — named for what it says about the write,
#: not for the kind, since `MODAL_KINDS` may grow.
CREATES_KEY = "creates"

#: The `mode=` a creating write renders as, beside `replace` / `edit` / `delete` / `install`.
CREATE_MODE = "create"


class Form(dict[str, Any]):
    """A modal write whose target did not exist — a plain dict to every reader, plus the
    `creates` attribute `loop._land` records as the event's mark.

    An attribute, not a key: the payload stays what the model wrote.
    """

    def __init__(self, action: dict, creates: bool = True) -> None:
        super().__init__(action)
        self.creates = creates


def note_path(work: Path, name: str) -> Path:
    """Where a memory note lives — the one spelling `engine/memops.do_memory_write` uses, from
    the same `work_dir`, so the stamp and the write can never read different directories.
    """
    return work / ".memory" / f"{name}.md"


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
    return bool(name) and not note_path(work, name).exists()


def stamp(action: dict, ctx: Any) -> dict:
    """`action` carrying the fact when it creates, else `action` unchanged — the judge seam's
    one call, mirroring `kindaliases.Spelled`.

    Best-effort by design: a context without a routine dir, or a dir that cannot be read, leaves
    the action unstamped and the rendering exactly as it was before this existed.
    """
    try:
        from rsched.engine.loop.run_context import work_dir

        work = work_dir(ctx)            # a lighter context stand-in carries it too
    except (AttributeError, OSError, TypeError):
        return action
    return Form(action) if creates(action, work) else action


def event_mark(action: dict) -> dict[str, bool]:
    """The `assistant_action` event key naming this write's form — `{}` for most actions."""
    return {CREATES_KEY: True} if getattr(action, CREATES_KEY, False) else {}


def restored(event: dict) -> dict:
    """The action of one `assistant_action` EVENT, with its stamp — what every replay consumer
    calls instead of reading `event["payload"]` raw.

    The event carries the mark beside the payload, so a replay that read the payload alone would
    render `mode=replace` for a turn the live run rendered `mode=create`, and a regex tuned on
    one would then match the other.
    """
    payload = event.get("payload")
    payload = payload if isinstance(payload, dict) else {}
    return Form(payload) if event.get(CREATES_KEY) else payload
