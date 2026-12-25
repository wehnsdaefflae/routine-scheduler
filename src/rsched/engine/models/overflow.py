"""When the provider says the prompt did not fit: reading its rejection, and repairing the request.

`prompt/window.py` keeps a prompt inside the window the catalog states and never sees an error;
this module acts on the provider's own figures. Both repairs retry the SAME model: a prompt over
the wall travels with the request, so the next chain member would refuse it too, or answer from
a silently truncated context.

An overflow is recognised from what the failure declared (`endpoints/errorsignal.py`), never
from vendor phrases: a list that misses one would silently disarm the guard.
"""

from __future__ import annotations

import dataclasses

from rsched.config import ModelRef
from rsched.endpoints import errorsignal, failover
from rsched.endpoints.base import EndpointError
from rsched.engine.context.compaction import clamp_to_cap, estimate_input_tokens
from rsched.engine.prompt.window import _reserved_tokens, compact_if_needed
from rsched.health.log import log_health_event

from .serving import Serving, adopt

#: Shrink-and-retry recoveries one turn may spend per model. The first aims at the provider's
#: stated maximum; the second absorbs a tokenizer that counts heavier than our estimate.
_MAX_OVERSIZE_RETRIES = 2


def parse_overflow_pair(error) -> tuple[int | None, int | None]:
    """`(actual, maximum)` tokens a context-overflow failure states, None for each it does not.
    Pass the exception where there is one: its signal was read from the whole body, while its text
    is an excerpt.
    """
    signal = errorsignal.of(error)
    return signal.tokens if errorsignal.is_overflow(signal) else (None, None)


def parse_overflow_limit(error) -> int | None:
    """The maximum context tokens a context-overflow failure states, or None."""
    return parse_overflow_pair(error)[1]


def _overrides(loop) -> dict[tuple[str, str], int]:
    """This run's corrected windows by `(endpoint, model)`, which `window._override_window`
    re-applies every time the model is picked.
    """
    if getattr(loop, "_window_overrides", None) is None:
        loop._window_overrides = {}
    return loop._window_overrides


def _retry(loop, serving: Serving, ref: ModelRef) -> None:
    """Take the same model up again under its corrected window, its cooldown lifted: the provider
    was not at fault.
    """
    failover.clear(ref.endpoint, ref.model)
    adopt(loop, serving, (serving.endpoint, ref))


def shrink_window(loop, serving: Serving, exc: EndpointError) -> bool:
    """Whether the catalog claimed a larger window than the provider enforces, and the run now
    works to the provider's figure.

    The catalog is authoritative for sizing down, so a stated maximum at or above it is not this
    fault. `model_window_corrected` names the entry to fix.
    """
    ref, stated = serving.ref, parse_overflow_limit(exc)
    if stated is None or stated >= ref.context_tokens:
        return False
    key = (ref.endpoint, ref.model)
    overrides = _overrides(loop)
    if overrides.get(key, float("inf")) <= stated:
        return False    # already corrected to this figure: the window was not the whole fault
    overrides[key] = stated
    corrected = dataclasses.replace(ref, context_tokens=stated)
    clamped = clamp_to_cap(loop.messages, stated, _reserved_tokens(loop, corrected))
    ctx = loop.ctx
    ctx.transcript.event("compaction", {"window_guard": {
        "model": serving.label, "configured_tokens": ref.context_tokens,
        "provider_max_tokens": stated, "corrected_tokens": stated,
        **({"clamp": clamped} if clamped else {})}})
    log_health_event(ctx.server.routines_home, "model_window_corrected",
                     routine=ctx.routine.slug, run_id=ctx.run_id,
                     detail=(f"{serving.label}: catalog claims "
                             f"{ref.context_tokens:,} context tokens but the provider "
                             f"enforces {stated:,} tokens — run continues on "
                             f"{stated:,} tokens; correct the catalog entry"))
    _retry(loop, serving, corrected)
    return True


def _retry_window(loop, ref: ModelRef, *, actual: int | None, stated: int | None,
                  estimate: int) -> int:
    """The window to shrink the prompt into, in our estimate's own currency.

    Scaled by estimate / actual where the provider counted the prompt, since our figures run
    light by that factor. Floored so an odd ratio cannot shrink it to nothing, but never above
    the stated maximum, or the retry would go over the wall again.
    """
    target = stated if stated is not None else int((actual or estimate) * 0.9)
    if actual and actual > 0 and estimate:
        target = min(target, int(target * estimate / actual))
    target = max(target, _reserved_tokens(loop, ref) + 1_000)
    return target if stated is None else min(target, stated)


def shrink_prompt(loop, serving: Serving, exc: EndpointError) -> bool:
    """Whether the prompt overflowed a window the catalog states correctly, and has been shrunk
    for another try. False when the failure is no overflow.

    Raises when the prompt cannot be shrunk, or the turn's allowance is spent: the turn dies
    naming its size instead of degrading onto a truncated context.
    """
    actual, stated = parse_overflow_pair(exc)
    if stated is None and actual is None:
        return False
    ctx, ref = loop.ctx, serving.ref
    before = estimate_input_tokens(loop.messages)
    target = _retry_window(loop, ref, actual=actual, stated=stated, estimate=before)
    key = (ref.endpoint, ref.model)
    attempt = serving.oversize_attempts.get(key, 0) + 1
    if attempt > _MAX_OVERSIZE_RETRIES:
        raise EndpointError(
            f"prompt still too long after {_MAX_OVERSIZE_RETRIES} shrink attempts "
            f"({before:,} estimated tokens"
            + (f" against a stated maximum of {stated:,} tokens)" if stated else ")"))
    serving.oversize_attempts[key] = attempt
    overrides = _overrides(loop)
    window = min(overrides.get(key, target), target)
    corrected = dataclasses.replace(ref, context_tokens=window)
    # The full path, archive and then clamp: a clamp alone would let each retry only append.
    compact_if_needed(loop, serving.endpoint, corrected)
    after = estimate_input_tokens(loop.messages)
    ctx.transcript.event("compaction", {"oversize_prompt": {
        "model": serving.label,
        **({"provider_counted_tokens": actual} if actual else {}),
        **({"provider_max_tokens": stated} if stated else {}),
        "estimated_before": before, "estimated_after": after,
        "retry_window_tokens": window, "attempt": attempt}})
    if after >= before:
        raise EndpointError(
            f"prompt is too long and cannot be shrunk further: {before:,} estimated "
            f"tokens, head+tail floor is incompressible"
            + (f", provider maximum {stated:,} tokens" if stated else ""))
    # Only now: a correction from a shrink that did not help must not outlive the failure.
    overrides[key] = window
    log_health_event(ctx.server.routines_home, "prompt_oversize_shrunk",
                     routine=ctx.routine.slug, run_id=ctx.run_id,
                     detail=(f"{serving.label} rejected a prompt of "
                             f"{actual or before:,} tokens"
                             + (f" against its {stated:,} maximum" if stated else "")
                             + f" — shrunk to ~{after:,} estimated tokens and retried on "
                             f"the same model (no failover: another model would receive "
                             f"the same prompt)"),
                     model=serving.label)
    _retry(loop, serving, corrected)
    return True
