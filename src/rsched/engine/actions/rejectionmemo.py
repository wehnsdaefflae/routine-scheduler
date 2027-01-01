"""What this RUN has already been refused, so a repeat is answered as a repeat.

A rejected reply and its correction are dropped as debris once the turn recovers, so the same
mistake recurs across turns against a prompt that no longer mentions it. Two memos with opposite
remedies: a schema REJECTION may succeed when rebuilt, so `recall` names the turn that first
earned it; a CAPABILITY refusal rests on config or ownership, which no run changes about itself,
so `answer_refusal` leaves one durable engine note and answers each repeat with the refusal.
Per run and in memory; a resumed leg reads its rejections back from the transcript (`rebuild`),
and the refusal half's durable note replays with the conversation. Neither ends a run, and
neither raises.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from rsched.engine.loop import enginenote

from .canon import brief_value, canon
from .diagnosis import field_help

#: The phrase every permanence claim carries — the one string tests and readers match on.
PERMANENCE_MARK = "permanent for this run"

#: How much of a rejection's message is its identity. The transcript's `error` event keeps exactly
#: this much, so a resumed leg files the very key the live one did.
KEY_CHARS = 1000

#: At most this many durable notes per run. One per distinct refused action is the point, but a
#: run that keeps inventing refused actions must not crowd its own prompt out with notices; past
#: the cap the repeat ANSWER — the load-bearing half — still fires for every one of them.
MAX_NOTES = 5


@dataclass
class _Refusal:
    """One capability refusal: the turn that first earned it, and how often it was attempted."""

    turn: int
    attempts: int


@dataclass
class _Memo:
    """One run's refusals. A rejection is keyed on its MESSAGE rather than the raw reply:
    different replies earn one identical message, and a model that fixes one field and breaks
    another has learned something.
    """

    #: rejection message → the turn it was FIRST earned at
    rejections: dict[str, int] = field(default_factory=dict)
    #: (kind, target, refusal text) → the capability refusal it earned
    refusals: dict[tuple[str, str, str], _Refusal] = field(default_factory=dict)


def _memo(loop: Any) -> _Memo:
    """This run's memo, created on first use."""
    memo: _Memo | None = getattr(loop, "_rejection_memo", None)
    if memo is None:
        memo = loop._rejection_memo = _Memo()
    return memo


def rejection_key(problems: Sequence[str]) -> str:
    """A schema rejection's identity: its problem lines as one string, which is also the
    `message` its `error` event records.
    """
    return "; ".join(str(p).strip() for p in problems)[:KEY_CHARS]


def rebuild(loop: Any, events: list[dict]) -> None:
    """Seed the rejections from the schema `error` events of a resumed leg's guard scope, so a
    reply the earlier leg was refused is answered as a repeat and not corrected from scratch.

    Each event carries the message and the turn `recall` filed; the FIRST turn a message was
    earned at stands, as it does live. An event naming no turn seeds nothing.
    """
    seen = _memo(loop).rejections
    for ev in events:
        payload = ev.get("payload")
        if ev.get("type") != "error" or not isinstance(payload, dict):
            continue
        message, turn = payload.get("message"), payload.get("turn")
        if (payload.get("where") == "schema" and isinstance(message, str) and message
                and isinstance(turn, int)):
            seen.setdefault(message, turn)


def recall(loop: Any, problems: Sequence[str], *, turn: int) -> str:
    """Record this schema rejection and return what to tell the model if the run already earned
    it — "" the first time a message is seen.

    On a repeat the sentence names the EARLIER turn, which the model can check against its own
    context, and the caller drops the provider grammar for that retry (a constrained decoder
    minting the same invalid object twice is its likeliest author). Mutates the memo, so call it
    ONCE per rejection.
    """
    try:
        message = rejection_key(problems)
        if not message:
            return ""
        seen = _memo(loop).rejections
        first = seen.get(message)
        if first is None:
            seen[message] = turn
            return ""
        # Cite only what the correction actually carries: `field_help` is empty for a field
        # with no description (`kind`).
        basis = "the field list above" if field_help(problems) else "the problem lines above"
        return (f"You have ALREADY EARNED THIS IDENTICAL REJECTION in this run, at turn {first}"
                f"{'' if first == turn else f' (this is turn {turn})'} — the same problem "
                "lines, word for word. The correction you were given then did not work, so "
                "repeating that reply with a small edit will not work either: build the action "
                f"again from {basis}, and if you cannot satisfy it, choose a "
                "DIFFERENT action you can satisfy (and say why in `say`) rather than sending a "
                "third attempt at this one. The schema constraint has been dropped for your "
                "next reply, so emit the whole object yourself.")
    except Exception:
        return ""


def _capability_refusal(loop: Any, action: dict, problems: list) -> str | None:
    """The refusal text when THIS problem list is the live policy's capability verdict on THIS
    action — None for anything else (a schema rejection, a missing file, a held lock: each may
    legitimately succeed next time).

    Asked of the policy rather than read off the message, and matched against the problems the
    validator actually returned: a schema-invalid action never reaches the grant gate.
    """
    policy = getattr(loop, "grants", None)
    if policy is None or not problems:
        return None
    refusal = policy.deny(action)
    if not refusal:
        return None
    return refusal if any(str(p) == refusal for p in problems) else None


def _note(action: dict, refusal: str, turn: int) -> str:
    return (f"the action `{canon(action)}` was REFUSED at turn {turn} by a CAPABILITY check, "
            f"and that refusal is {PERMANENCE_MARK} — what it gates is the user's to switch or "
            f"nobody's to switch, never the run's, so emitting the action again on a later turn "
            f"earns the same refusal and spends the turn for nothing. Refusal, word for word: "
            f"{refusal}")


def _repeat(action: dict, refusal: str, *, first: int, attempts: int) -> str:
    return (f"REPEAT — `{canon(action)}` is an action this run ALREADY had refused at turn "
            f"{first}; this is attempt {attempts}. The refusal is a CAPABILITY check — it rests "
            f"on config or ownership, which no run changes about itself — so it is "
            f"{PERMANENCE_MARK}: no re-wording, no later turn and no retry can make this action "
            f"land. Do not emit it again — take the route the refusal itself names (below), and "
            f"carry on with the work that does not need the capability. The refusal, word for "
            f"word: {refusal}")


def answer_refusal(loop: Any, action: dict, problems: list) -> list:
    """The problems this action's judgement hands back, given what the run already knows.

    Unchanged for everything except a capability refusal: the first one posts its durable engine
    note (which, unlike the correction, is not debris), a later identical one comes back as the
    REPEAT sentence quoting the gate's refusal whole, because that text names the route out.
    The verdict itself is never replayed — the live policy is re-asked every call, so an
    `allow once` folded in mid-run makes the next attempt legal. No wrong-turn row is filed
    here: the schema-retry seam files the one this rejection earns.
    """
    try:
        refusal = _capability_refusal(loop, action, problems)
        if refusal is None:
            return problems
        refusals = _memo(loop).refusals
        key = (str(action.get("kind") or ""), brief_value(action), refusal)
        turn = loop.ctx.turn + 1                     # the turn being composed
        seen = refusals.get(key)
        if seen is None:
            refusals[key] = _Refusal(turn, attempts=1)
            if len(refusals) <= MAX_NOTES:
                enginenote.append(loop, _note(action, refusal, turn))
            return problems
        seen.attempts += 1
        return [_repeat(action, refusal, first=seen.turn, attempts=seen.attempts)]
    except Exception:
        return problems
