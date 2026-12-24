"""The `assistant_action` event's MARKS — facts about a turn that its payload must not carry.

A mark records something the engine knows about an action which the action itself does not say:
how the model SPELLED it (`kindaliases`, D290), whether a modal write CREATES its target
(`writeform`, D342). Each is stamped once, at the judge seam, and travels with that one action,
so each element of a chain carries its own.

They are EVENT keys, never payload keys, and that is the whole point: what is recorded, replayed
to the model and sent back is the action the model actually wrote. A mark sits beside the
payload, like `turn` and `phase`.

One seam rather than a call per mark, because `loop._land` is where a mark becomes durable and a
mark nobody records is a fact the next reader cannot have.
"""

from __future__ import annotations

from typing import Any

from . import kindaliases, writeform

#: Every module contributing marks — asked in order, merged left to right.
_SOURCES = (kindaliases, writeform)


def of(action: dict) -> dict[str, Any]:
    """The event keys marking this action — `{}` for most actions."""
    out: dict[str, Any] = {}
    for source in _SOURCES:
        out |= source.event_mark(action)
    return out
