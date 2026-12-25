"""What a person's free-text reply to a decision MEANS — approve, decline, or neither.

A blocking approval settles only on a clear yes or a clear no, and an access request only on a
typed decision. Anything else is a message to the run: it is held for delivery and the wait goes
on, so a question back can never be taken for consent.
"""

from __future__ import annotations

from rsched.permissions import rootmodes

from .grantoverlay import DECISIONS

# Natural affirmatives count: approval answers arrive as free text ("Do it. The mail is …").
_APPROVE_WORDS = frozenset({"approve", "approved", "yes", "y", "ok", "okay", "go", "accept",
                            "confirm", "do", "sure", "yep", "yeah", "proceed", "ja"})
_DECLINE_WORDS = frozenset({"decline", "declined", "no", "n", "deny", "denied", "reject",
                            "rejected", "stop", "cancel", "don't", "dont", "nein", "nope",
                            "never", "skip"})

#: Question types settled ONLY by a clear approve/decline: every authoring approval, and a root
#: command the risk check held. An approval type missing here would settle on any reply.
_APPROVAL_QTYPES = frozenset({"util-approval", "rule-approval", "reminder-approval",
                              rootmodes.QTYPE})


def _head_word(text: str) -> str:
    words = text.strip().lower().split()
    return words[0].strip(".,!:;") if words else ""


def is_approval(text: str) -> bool:
    """Does this reply open with an affirmative?"""
    return _head_word(text) in _APPROVE_WORDS


def settles_approval(text: str) -> bool:
    """Is this reply a clear approve OR a clear decline?"""
    return _head_word(text) in _APPROVE_WORDS | _DECLINE_WORDS


def held_not_settled(qtype: str, answer: dict) -> bool:
    """Does this reply FAIL to settle a question of this type, so the wait must go on?

    A defer marker and an ask-back are never held: each ends the wait on its own terms.
    """
    if not answer.get("text") or answer.get("defer") or answer.get("intermediate"):
        return False
    if qtype in _APPROVAL_QTYPES:
        return not settles_approval(str(answer["text"]))
    if qtype == "request":
        return answer.get("decision") not in DECISIONS
    return False
