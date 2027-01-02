"""The SIDE FIELDS — `note`, `remind`, `remind_feedback`, `role_swap`, `effort_swap` — which ride
every action kind beside `say`: which they are, their checks, and what an accepted action's
fields do.

A side field is a turn-free effect the engine files, never an argument to the action: valid on
any kind, required by none. Every reader derives from the tuples here, so a new side field is
one line. `remind` and `remind_feedback` are applied by the loop AFTER its interception check,
so a reminder authored this turn never holds the action it rode on.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from rsched.engine.memory import notes
from rsched.engine.models import effortswap, roleswap
from rsched.engine.reminders import fields as reminderfields

if TYPE_CHECKING:
    from rsched.permissions.grantpolicy import GrantPolicy

#: The two that ride every kind only while the `reminders` capability is on.
REMINDER_FIELDS = ("remind", "remind_feedback")
#: The side fields the engine FILES — a note, a reminder, a label on one. Each is ABOUT the
#: action, so two actions differing only in these are one action written twice.
FILED_FIELDS = ("note", *REMINDER_FIELDS)
#: …plus the two that STEER the next turn: which model answers it, and how hard it thinks.
SIDE_FIELDS = (*FILED_FIELDS, "role_swap", "effort_swap")

#: A whole ELEMENT named after a filed side field — `<note>…</note>`, attributes allowed. Neither
#: tag alone qualifies: a run quoting `<note>` in a sentence is describing the channel, and a
#: check firing on a bare mention would leave the engine unable to describe itself.
_ELEMENT_IN_SAY = re.compile(r"<(" + "|".join(FILED_FIELDS) + r")(?:\s[^>]*)?>.*?</\1\s*>",
                             re.IGNORECASE | re.DOTALL)


def problems(action: dict, grants: GrantPolicy | None = None) -> list[str]:
    """Every side field's problems, as sentences for the schema-retry cycle. Pure.

    `grants` reaches the reminder checks alone (a capability). `note` has no check of its own:
    its length is truncated, never refused.
    """
    return (reminderfields.field_problems(action, grants)
            + _markup_problems(action)
            + roleswap.field_problems(action)
            + effortswap.field_problems(action))


def _markup_problems(action: dict) -> list[str]:
    """A filed side field written INSIDE `say` as markup. `say` is published verbatim, so the
    markup would reach the reader and the field would never be filed; refused before the action
    becomes a turn, the run re-emits with the text in the real field and nothing is lost.
    """
    say = str(action.get("say") or "")
    if not (hit := _ELEMENT_IN_SAY.search(say)):
        return []
    field = hit.group(1).lower()
    return [(f"`say` contains a <{field}> tag. `say` is PROSE and is published verbatim, so "
             f"the markup would appear to the reader and the {field} would never be filed. "
             f"Put that text in the action's own `{field}` field (it rides any action at no "
             f"turn cost) and leave `say` as the narration.")]


def land(loop: Any, action: dict) -> None:
    """Apply the side fields of an action that became a turn: `note` is stamped into
    `state/notes.md`, `role_swap` re-points the `main` role for the NEXT completion, and
    `effort_swap` sets the effort that role is served at.

    Best-effort: a side field that cannot be filed never fails the turn, and the transcript
    keeps the raw field.
    """
    notes.capture(loop.ctx, action)
    roleswap.apply(loop, action)
    effortswap.apply(loop, action)
