"""What the assist layer keeps about ONE run, on `loop.assists`.

`assist.configure` creates it and `assist.rebuild` re-seeds a resumed leg's guards from the
transcript, so a guard here must always be nameable from a recorded event. The two watermarks are
deliberately not carried: they are the leg's own.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

#: How many actions rules may have the engine perform at one turn boundary, and within one guard
#: scope. An assist past either does not fire, so it may still fire when there is room.
MAX_PER_BOUNDARY = 2
MAX_PER_SCOPE = 6

if TYPE_CHECKING:
    from pathlib import Path

    from rsched.library.assists import Assist


@dataclass
class AssistState:
    """The declared assists and the guards that keep each from nagging."""

    #: The assists of the rules the routine holds; emptied for a leg that practises none.
    declared: list[Assist] = field(default_factory=list)
    #: Keys that fired in this guard scope: each at most once.
    fired: set[str] = field(default_factory=set)
    #: Has an assist already deferred a finish in this scope? At most one across all of them.
    finish_deferred: bool = False
    #: Fired assists whose action the next turn boundary performs, in order…
    due: list[Assist] = field(default_factory=list)
    #: …and how many this guard scope has had, refused ones included.
    performed: int = 0
    #: key -> holds of this run not yet labelled (`holdlabels.py`).
    owed: dict[str, int] = field(default_factory=dict)
    #: Repos found clean this run: their HEAD restores whatever the run does to them…
    undo_points: set[Path] = field(default_factory=set)
    #: …and the one found for the action in flight, which its observation will name.
    undo_found: Path | None = None
    #: `ctx.user_replies` at the last boundary; None until this leg's first.
    user_replies: int | None = None
    #: `(ctx.user_replies, texts read)` when the person's words were last read for a complaint.
    words_read: tuple[int, int] | None = None

    def room_to_perform(self) -> bool:
        """May one more assist that performs an action fire?"""
        return (len(self.due) < MAX_PER_BOUNDARY
                and self.performed + len(self.due) < MAX_PER_SCOPE)

    def take_due(self) -> list[Assist]:
        """The actions to perform at this boundary, counted against the scope and handed over."""
        taken, self.due = self.due, []
        self.performed += len(taken)
        return taken
