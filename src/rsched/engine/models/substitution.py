"""What a substituted model is told about its own situation: who it is, and what it has lost.

The prompt states the context window once, for the model the routine was bound to, and is only
ever appended to. A fallback may serve a smaller window, and from then on that figure is false.
This module only adds prose; it never vetoes a switch.
"""

from __future__ import annotations

from rsched.endpoints.base import EndpointError
from rsched.engine.loop import enginenote, turndebris


def announce(loop, chain, failed_ref, new_ref, exc: EndpointError) -> None:
    """Tell the model now serving what happened to it: who it is, and what it has lost."""
    _notice(loop, failed_ref, new_ref, exc)
    _window_correction(loop, chain, new_ref)


def _notice(loop, failed_ref, new_ref, exc: EndpointError) -> None:
    """Tell the model now serving that it is the fallback. Turn debris: it steers only the reply
    it inherits, and the transcript's failover event is the durable record.
    """
    rungs = loop.ctx.failover_rungs
    step = "one rung" if rungs == 1 else f"{rungs} rungs"
    failed = f"{failed_ref.endpoint}/{failed_ref.model}"
    serving = f"{new_ref.endpoint}/{new_ref.model}"
    configured = loop.ctx.configured_model or failed
    turndebris.append(loop, {"role": "user", "content": (
        f"[MODEL FAILOVER — you are no longer the model this routine was configured with]\n"
        f"{failed} failed hard ({str(exc)[:200]}), so this turn "
        f"and the rest of the run are served by {serving} — {step} down "
        f"the fallback chain from {configured}.\n"
        f"This is a transport failure, not a judgment about the work. Two things follow for "
        f"you: hold the action schema exactly (a fallback model's most common failure is a "
        f"field-shifted action that is schema-valid but wrong), and if you cannot carry the "
        f"task at this rung, say so in a finish summary naming this switch — do not diagnose "
        f"the routine's own model, which is not what failed.")})


def _step_down(loop, bound: int, serving: int) -> bool:
    """Whether this substitution costs the run window it has not already been told about.

    Measured against the bound model, whose figure CAPABILITIES states, and never against the
    rung that failed. Latched at the smallest window announced, so no correction is repeated.
    """
    if not (bound and serving) or serving >= bound:
        return False
    floor = getattr(loop, "_substitution_floor", 0) or bound
    if serving >= floor:
        return False
    loop._substitution_floor = serving
    return True


def rebuild(loop, events: list[dict]) -> None:
    """The guard scope's resume seed (engine/loop/guardscope.py): a window already announced stays
    announced. Read from the note itself, since the resumed leg may resolve another chain.
    """
    floors = [int(payload["substitution_floor"])
              for ev in events if ev.get("type") == "user_injection"
              for payload in [ev.get("payload") or {}]
              if payload.get("substitution_floor")]
    loop._substitution_floor = min(floors) if floors else 0


def _window_correction(loop, chain, new_ref) -> None:
    """Correct the run's standing window figure, durably, because it plans every read against it.
    The section holding the stale figure is named, so the run can settle the contradiction.
    """
    bound = chain[0][1] if chain else new_ref
    if not _step_down(loop, bound.context_tokens, new_ref.context_tokens):
        return
    serving = f"{new_ref.endpoint}/{new_ref.model}"
    enginenote.append(loop, (
        f"CONTEXT WINDOW REDUCED — this run is being served by a SUBSTITUTE model with a "
        f"SMALLER context window than the one it was configured with.\n"
        f"{bound.endpoint}/{bound.model} ({bound.context_tokens:,} tokens) is the model your "
        f"CAPABILITIES section was written for; {serving} ({new_ref.context_tokens:,} tokens) "
        f"is serving you from here. That CAPABILITIES figure is now wrong and cannot be "
        f"rewritten — this run's prompt is only ever appended to.\n"
        f"Budget against {new_ref.context_tokens:,} tokens from now on: page large files with "
        f"read_file ranges instead of reading them whole, keep observations small, and move "
        f"anything load-bearing into a durable store (a `note`, memory_write) "
        f"earlier than you otherwise would — the archive that elides the middle of this "
        f"conversation now bites proportionally sooner. If a turn fails on prompt size, that "
        f"is this substitution and not a fault in your own planning."),
        substitution_floor=new_ref.context_tokens)
