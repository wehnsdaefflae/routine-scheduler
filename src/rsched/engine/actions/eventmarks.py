"""The MARKS an action carries beside its payload — what the engine knows about a turn that the
action itself does not say: how the model spelled it (`kindaliases`), whether a modal write
creates its target (`writeform`).

A mark is an attribute of the action object and an EVENT key of its `assistant_action` record,
never a payload key: what is recorded, replayed to the model and sent back is the action the
model wrote. Each is stamped once, at the judge seam, and travels with that one action, so every
element of a chain carries its own.
"""

from __future__ import annotations

from typing import Any


class Marked(dict[str, Any]):
    """An action with marks — a plain dict to every reader, plus `marks`. A copy
    (`dict(action)`, a JSON round trip) is the payload alone, by design.
    """

    def __init__(self, action: dict, marks: dict[str, Any]) -> None:
        super().__init__(action)
        self.marks = marks


def mark(action: dict, **marks: Any) -> Marked:
    """`action` carrying `marks`, on top of any it already carries."""
    return Marked(action, {**of(action), **marks})


def of(action: dict) -> dict[str, Any]:
    """The event keys marking this action — `{}` for most actions."""
    return dict(action.marks) if isinstance(action, Marked) else {}
