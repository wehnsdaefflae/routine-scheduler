"""THIS turn's debris — the messages that exist only to elicit the turn's action.

A schema retry's rejected reply and its correction, a refused finish and the note re-driving
the turn, a failover notice: each would otherwise be re-read on every remaining turn, so
`completion.next_action` drops them once the turn's action is accepted (the transcript's error
events keep the record). Remembered BY IDENTITY, never by a list length: a mid-turn model
switch can compact and rebuild the list, and holding the debris keeps each id unique.
"""

from __future__ import annotations


def configure(loop) -> None:
    """This layer's run state: the debris of the turn being asked for, none before the first."""
    loop._turn_debris = []


def new_turn(loop) -> None:
    """Start the turn about to be asked for with nothing to drop."""
    loop._turn_debris = []


def append(loop, *messages: dict) -> None:
    """Append messages to the live prompt that the turn's accepted action makes moot."""
    loop.messages.extend(messages)
    loop._turn_debris.extend(messages)


def head_index(loop) -> int | None:
    """Where THIS turn's debris begins in the live prompt, or None while there is none.

    An engine note the retry loop posts must land BEFORE the debris: `rejectionmemo` reads the
    correction as the LAST user message. Found by identity, like `drop`.
    """
    for position, message in enumerate(loop.messages):
        if any(message is held for held in loop._turn_debris):
            return position
    return None


def drop(loop) -> None:
    """Remove this turn's debris from the live prompt, wherever compaction has left it."""
    if loop._turn_debris:
        gone = {id(m) for m in loop._turn_debris}
        loop.messages[:] = [m for m in loop.messages if id(m) not in gone]
    loop._turn_debris = []
