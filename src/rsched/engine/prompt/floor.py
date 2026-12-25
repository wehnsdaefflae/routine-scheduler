"""THE PROMPT FLOOR AT BOOT — fit the composed prompt into the window, and state what that cost.

A run whose prompt already exceeds its model's window before turn one is STARTED all the same:
the middle is elided, oversized bodies are trimmed, and the loss is said — an engine note in the
live prompt and a health event carrying the same facts as fields. A thread that answers from a
smaller context is worth more than one that cannot be continued at all, and nothing is
destroyed: the transcript keeps the full conversation. No model call is made before turn one,
no cache exists yet to break, and nothing here may fail a boot.
"""

from __future__ import annotations

from rsched.config.models import ModelRef
from rsched.engine.context.compaction import (
    KEEP_HEAD_MSGS,
    KEEP_TAIL_MSGS,
    clamp_to_cap,
    estimate_input_tokens,
    maybe_compact,
    window_ceiling_tokens,
)
from rsched.engine.loop import enginenote
from rsched.engine.loop.run_context import RunContext
from rsched.health.log import log_health_event

from . import window

#: The event name; must also be registered in `health.vocab.EVENTS` or no filter sees it.
EVENT = "prompt_floor_over_window"

#: Room kept for the note this module appends — the statement is part of the prompt, so part
#: of the budget. Generous on purpose: the note is a few hundred tokens at most.
_NOTE_TOKENS = 400


def check(loop) -> dict | None:
    """Fit this run's composed prompt into its model's window, before turn one.

    Returns what the compaction did (and what it could not do), or None when nothing was due —
    the common case, a prompt that already fits. The window compared is the CATALOG's; acting
    on an estimate is acceptable because compaction is not a veto. Never raises: `boot` calls
    it for effect.
    """
    try:
        ctx = getattr(loop, "ctx", None)
        if ctx is None or not getattr(loop, "messages", None):
            return None
        needed = int(estimate_input_tokens(loop.messages))
        _endpoint, ref = ctx.registry.for_model("main", ctx.routine.models, ctx.routine.efforts)
        context = int(ref.context_tokens or 0)
        reserved = window.reserved_tokens(loop, ref)
        ceiling = window_ceiling_tokens(context, reserved)
        if context <= 0 or needed <= ceiling:
            return None
        info = _fit(loop, context, reserved)
        info.update(floor_tokens=needed, window_tokens=context, ceiling_tokens=ceiling,
                    model=_model_name(ref))
        _state_the_loss(loop, info)
        _file_event(ctx, info)
        return info
    except Exception:
        # Best-effort: an unresolvable model or malformed message list is not fitted and the run
        # starts unchanged. (A compaction that RUNS and still cannot fit records `fits: false`.)
        return None


def _model_name(ref: ModelRef) -> str:
    return str(ref.name or ref.model or "?")


def _fit(loop, context: int, reserved: int) -> dict:
    """Elide the middle, then trim what is left, to the window's input ceiling LESS the note.

    `after_tokens` is the compaction's result, measured before the note is appended, and
    `fits` already accounts for it: the prompt the first request carries is this plus
    `_NOTE_TOKENS`. When it cannot fit (head, tail and system prompt are incompressible) that
    is recorded, not retried: the first completion fails at the provider as it would have.
    """
    target = window_ceiling_tokens(context, reserved + _NOTE_TOKENS)
    records = getattr(loop, "turn_records", None) or []
    loop.messages, elided = maybe_compact(loop.messages, records, target)
    clamped = clamp_to_cap(loop.messages, context, reserved + _NOTE_TOKENS)
    after = int(estimate_input_tokens(loop.messages))
    return {"elided_messages": int((elided or {}).get("elided_messages") or 0),
            "clamped_messages": int((clamped or {}).get("clamped_messages") or 0),
            "after_tokens": after, "target_tokens": target, "fits": after <= target}


def _state_the_loss(loop, info: dict) -> None:
    """Say what the compaction cost, where it is actually read: one engine note reaches both the
    live prompt and the rendered `user_injection`.
    """
    opening = (f"HARD COMPACTION BEFORE TURN ONE (D223): this thread's composed prompt measured "
               f"{info['floor_tokens']:,} estimated tokens against {info['model']}'s "
               f"{info['window_tokens']:,}-token window, so as it stood it could not have "
               f"completed a single turn.")
    parts = [opening]
    if info["elided_messages"]:
        parts.append(f"The MIDDLE was dropped to make it fit: {info['elided_messages']} "
                     f"messages are no longer in your context, leaving ~{info['after_tokens']:,} "
                     f"estimated tokens. The first {KEEP_HEAD_MSGS} messages and the last "
                     f"{KEEP_TAIL_MSGS} are intact, and the digest above is one line per dropped "
                     f"turn — that is all of the middle you can see.")
    if info["clamped_messages"]:
        parts.append(f"{info['clamped_messages']} oversized message bodies were truncated in "
                     f"place, each marked where it was cut.")
    if not info["elided_messages"] and not info["clamped_messages"]:
        parts.append("There was no middle to drop and no body worth truncating: the opening "
                     "prompt alone is over the window.")
    if not info["fits"]:
        parts.append("It still does not fit — the head, the tail and the system prompt are "
                     "incompressible. Expect the first completion to be refused for length, and "
                     "say so rather than retrying it unchanged.")
    parts.append("Nothing was destroyed: the full conversation is on disk in this run's "
                 "transcript.jsonl and read_file reaches it. Answer from what you can see, and "
                 "say when an answer depends on what was dropped.")
    enginenote.append(loop, " ".join(parts))


def _file_event(ctx: RunContext, info: dict) -> None:
    """The health event, with FIELDS saying what was done: `fits: false` is the row a sweep
    must be able to find.
    """
    verdict = (f"compacted to ~{info['after_tokens']:,} estimated tokens" if info["fits"]
               else "still over the window afterwards — head, tail and system prompt are "
                    "incompressible, so the first completion will be refused for length")
    log_health_event(
        ctx.server.routines_home, EVENT, routine=ctx.routine.slug, run_id=ctx.run_id,
        detail=(f"the composed prompt estimated {info['floor_tokens']:,} tokens against "
                f"{info['model']}'s {info['window_tokens']:,}-token window: the run was started "
                f"and its middle hard-compacted first (D223) — {info['elided_messages']} "
                f"messages elided, {info['clamped_messages']} bodies trimmed, {verdict}. The "
                f"loss is stated in the run's own prompt and transcript."),
        floor_tokens=info["floor_tokens"], window_tokens=info["window_tokens"],
        ceiling_tokens=info["ceiling_tokens"], after_tokens=info["after_tokens"],
        elided_messages=info["elided_messages"], clamped_messages=info["clamped_messages"],
        fits=info["fits"], model=info["model"])
