"""The engine note that states the action contract in full, as the prompt holds it.

It is found by its opening words and never by a flag: the archive pass elides it, the clamp can
cut it, and a resumed leg replays it, so only the message list says whether the run can read it.
"""

from __future__ import annotations

#: The note's first words, engine prefix included. A replayed note opens with them too.
OPENING = "ENGINE NOTE: this turn is served without the structured-output grammar"


def is_contract(message: dict) -> bool:
    """Is this message the contract note, whole or cut?"""
    return str(message.get("content") or "").startswith(OPENING)


def is_whole(message: dict) -> bool:
    """Is it the contract note with its last line still there? The note ends with the closing
    brace of the schema, and a cut one with the clamp's marker.
    """
    return is_contract(message) and str(message["content"]).endswith("}")


def stated(messages: list[dict]) -> bool:
    """Can the run read the whole contract in this prompt?"""
    return any(is_whole(m) for m in messages)


def cut(messages: list[dict]) -> bool:
    """Is a cut copy all the prompt holds? The clamp cuts this note last, so nothing else was left
    to give way: the window it was fitted to cannot hold the whole contract.
    """
    return not stated(messages) and any(is_contract(m) for m in messages)


def keep_last(messages: list[dict]) -> None:
    """Take out every copy but the last. A replay reads each statement the transcript holds, while
    the live prompt never held two.
    """
    last = next((m for m in reversed(messages) if is_contract(m)), None)
    messages[:] = [m for m in messages if m is last or not is_contract(m)]


def drop(messages: list[dict]) -> None:
    """Take out every copy, before the contract is stated again: a cut one says nothing more."""
    messages[:] = [m for m in messages if not is_contract(m)]
