"""A resumed leg is TOLD when its last action's outcome is UNKNOWN.

The engine records `assistant_action` BEFORE dispatch and the `observation` after it, so a
process killed between the two leaves an action with no result — and a model that sees none for
an OUTWARD action (mail sent, a claim filed) is likely to issue it AGAIN. Boot answers each such
action with an ordinary `observation` event (payload kind `outcome_unknown`), which a later
resume replays verbatim. It reports the ABSENCE of a result, so it grounds nothing
(`donothing.NON_GROUNDING_KINDS`) and keeps the dead action's kind out of its own `kind` field.
"""

from __future__ import annotations

#: The observation payload kind. One string, read by the renderer below and by
#: `donothing.NON_GROUNDING_KINDS`.
KIND = "outcome_unknown"


def unanswered(events: list[dict]) -> list[dict]:
    """The TRAILING `assistant_action` events whose `observation` was never written.

    Scanned backwards and stopped at the first `observation`; other event types are passed
    over. Returned in transcript order. A chained reply observes each element in turn, so a
    kill leaves at most the one element that was running.

    `finish` is excluded EXPLICITLY: it writes no observation, so every normally finished run
    ends in a bare `assistant_action` — and a trailing `finish` EVENT is no test either, since
    a kill between the finish action and its event leaves the same bare shape.
    """
    out: list[dict] = []
    for ev in reversed(events):
        etype = ev.get("type")
        if etype == "observation":
            break
        if etype != "assistant_action":
            continue
        if (ev.get("payload") or {}).get("kind") == "finish":
            continue          # the trap named above, not an oversight
        out.append(ev)
    out.reverse()
    return out


def note(action_kind: str) -> str:
    """The words the resumed leg reads. Prompt surface (`docs/prompt-anatomy.md`), so they live
    here alone and both the live write and every later replay render them from this one place.
    """
    return (f"OBSERVATION (outcome UNKNOWN): the process ended while your `{action_kind}` "
            "action was running, so its result was never recorded. It may or may not have "
            "taken effect — check its effect before repeating it. Anything it would have done "
            "outside this run (a message sent, a file written, a request filed) may already "
            "have happened.")


def format_unknown(obs: dict, kind: str) -> str | None:
    """This kind's wording for `observations.render`; None for any other."""
    if kind != KIND:
        return None
    return note(str(obs.get("action_kind") or "?"))


def record(ctx, events: list[dict]) -> None:
    """Answer every unanswered trailing action, on disk AND in `events`.

    Appending to `events` (what boot replays from) puts the note in the resumed leg's first
    prompt; writing it to the transcript makes a later resume replay the same words. Written on
    the dead action's own turn, so it reads as that action's answer.
    """
    for ev in unanswered(events):
        turn = ev.get("turn")
        events.append(ctx.transcript.event(
            "observation",
            {"kind": KIND, "action_kind": str((ev.get("payload") or {}).get("kind") or "?")},
            turn=turn if isinstance(turn, int) else None))
