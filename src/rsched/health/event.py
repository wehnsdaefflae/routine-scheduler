"""One health event's contract with every reader of the stream: what a row means, which keys it
carries and how a reader must treat it. `vocab.EVENTS` is the table of them.
"""

from __future__ import annotations

from dataclasses import dataclass

#: A blocked-work row whose every filing is a distinct thing that happened: its magnitude is a
#: count.
INCIDENT = "incident"
#: A blocked-work row that says one fact stayed true: its magnitude is the span it has stood for.
STANDING = "standing"

#: What an event's `routine` field names, by the word the blocked fold serves it under. An id says
#: nothing about itself, so the event has to: `routine` (or a conversation), a `lane` id, a `repo`
#: by its directory name, an `item` some daemon pass was servicing (a routine, a lane, a
#: connection; `(daemon)` or `(library)` where it was no single one), or `instance` — the field
#: is empty.
SUBJECT_KINDS = ("routine", "lane", "repo", "item", "instance")


@dataclass(frozen=True)
class Event:
    """One event name's contract with every reader of the stream.

    `doc` says what a row means, who files it and what `routine`/`run_id` hold. `fields` are
    the structured keys it may carry beside the common five (ts, event, routine, run_id,
    detail). `blocked` is the console's label when the event means WORK THAT WAS DUE DID NOT
    HAPPEN, and marks it as blocked work. `standing` marks a blocked event whose writer latches
    to one row a day while one fact holds. `cooldown_h` keeps a second filing for the same
    routine quiet for that many hours. `subject` is one of `SUBJECT_KINDS`.
    """

    doc: str
    fields: tuple[str, ...] = ()
    blocked: str = ""
    standing: bool = False
    cooldown_h: float | None = None
    subject: str = "routine"

    def __post_init__(self) -> None:
        if self.subject not in SUBJECT_KINDS:
            raise ValueError(f"unknown subject kind {self.subject!r}")
        # Only a blocked row has a magnitude to put a unit on.
        if self.standing and not self.blocked:
            raise ValueError("a standing event must be blocked work")
        # The blocked fold reads each row's magnitude off the rows themselves: a suppressed
        # incident is a fact uncounted, a suppressed standing row a span cut short.
        if self.cooldown_h is not None and self.blocked:
            raise ValueError("a blocked-work event is never cooled down")
