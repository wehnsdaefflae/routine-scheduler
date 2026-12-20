"""When a turn comes back WRONG — transport failure, model refusal, or an empty reply.

The happy path is one call and one parsed action; these
are the three ways it does not arrive, and each degrades rather than killing the run: a
transport error walks the failover chain, a refusal is classified and referred (endpoints are
model TRANSPORTS, so a refusal is a transport fact, not the run's verdict), and an empty reply
is retried before it can read as a silent finish.
"""

from __future__ import annotations

import json

from ..endpoints import errorsignal, failover
from ..endpoints.base import EndpointError
from ..health_events import log_health_event
from . import mediafallback, refusal, substitution, turndebris
from .compaction import estimate_input_tokens
from .mediafallback import apply_media_fallback
from .overflow import _recover_oversize_prompt, _shrink_window_to_provider


def _failover_reason(exc: EndpointError) -> str:
    """Classify a hard failure for the health stream: rate_limit · auth · refusal · empty ·
    server · other — the CLASS a `model_failover` event carries, not the provider prose.

    The basis is what the failure DECLARED (R3108): its status and error.code / error.type
    (`endpoints/errorsignal.py`), or for the engine's own findings the `engine=` set at the
    raise — never phrases matched in the body. `other` stays an honest bucket.
    """
    return errorsignal.failover_class(errorsignal.of(exc))


def _turn_needs(loop) -> dict:
    """What THIS turn's request needs of any model that takes it over: whether it carries
    images, and how big the prompt is. Both travel with the request, so a chain member
    that cannot hold them is the worse choice (endpoints/failover.fits).
    """
    return {"has_media": any(m.get("media") for m in loop.messages),
            "prompt_tokens": estimate_input_tokens(loop.messages)}


def _recover_transport(loop, chain, endpoint, ref, exc: EndpointError,
                        refstate: dict | None = None) -> tuple:
    """The completion call failed with a hard EndpointError — the runtime nets, in order.

    Ordered by one question: would another model, given this exact request, succeed? A fault
    of the ENDPOINT (5xx, timeout, 429, credentials, refusal, repeated empties) is the chain's
    to absorb; a fault of the REQUEST travels with it to the next model, so it is repaired here.

    Net 0: an overflow whose stated maximum is below the configured window is a lying catalog
    entry — shrink the run-local window and retry the SAME model once
    (_shrink_window_to_provider). Net 0b: an overflow that CONFIRMS the window re-runs the
    shrink path under the provider's numbers and retries the same model, never marking it
    failed (_recover_oversize_prompt). Net 1: an image the endpoint couldn't show becomes
    vision-util text and the SAME model retries, its cooldown lifted. Net 1b: a REFUSAL the
    gateway forwarded as a 400 — the classifier stopped the request before any completion
    existed, so no stop_reason will ever name it — arms the uncensored takeover BEFORE the
    chain, once per turn (the refstate latch _handle_refusal shares): the chain is censored
    models that refuse the same content, so walking it burns rungs the uncensored binding
    exists to serve (R3680's class). Net 2: a genuine hard failure advances down the fallback
    chain; chain exhausted → re-raise. Returns the (endpoint, ref) to retry on.
    """
    shrunk = _shrink_window_to_provider(loop, endpoint, ref, exc)
    if shrunk is not None:
        failover.clear(ref.endpoint, ref.model)   # the CONFIG, not the provider, was at fault
        return shrunk
    oversize = _recover_oversize_prompt(loop, endpoint, ref, exc)
    if oversize is not None:
        failover.clear(ref.endpoint, ref.model)   # the REQUEST, not the provider, was at fault
        return oversize
    if apply_media_fallback(loop, exc):
        failover.clear(ref.endpoint, ref.model)
        return endpoint, ref
    # A 400 is the only shape a forwarded refusal takes — a completion stop reaches
    # _handle_refusal on its own; a 400 that is NOT a refusal (a bad field, an
    # oversize) already left through the repair nets above. The message is judged by
    # the ONE lawful prose classifier (engine/refusal.py); the transport never
    # matches phrases (R3108), so no string arrives here from the gateway's own hand.
    if (refstate is not None and not refstate.get("takeover_tried")
            and errorsignal.of(exc).status == 400
            and refusal.is_refusal(loop.ctx, str(exc))):
            refstate["takeover_tried"] = True   # one engage per turn, either seam
            pair = _engage_transport_refusal(loop, ref, exc)
            if pair is not None:
                refstate["transport_takeover"] = True
                refstate["role"] = "uncensored"   # D188: attributed to what serves it
                return pair
    switched = _switch_to_fallback(loop, chain, ref, exc)
    if switched is None:
        raise exc
    return switched


def _engage_transport_refusal(loop, ref, exc: EndpointError) -> tuple | None:
    """Engage the uncensored takeover for a transport-level refusal (engine/refusal.py's
    arm): one `refusal` transcript event naming the seam and the gateway's own forwarded
    message, then the (endpoint, ref) of the uncensored binding — or None (no uncensored
    role, a resolution failure, or the uncensored model itself the refuser) and the caller
    keeps the chain walk, which is the behaviour every one of those cases had before.

    The pair returns MEDIA-PREFLIGHTED (engine/mediafallback.media_preflight, D315): the
    uncensored binding is often non-multimodal, and the caller adopts it as a plain
    failover switch — the one path that skips `turntakeover.adopt_takeover`'s conversion —
    so the conversion happens HERE, once, before the request.
    """
    _, target = refusal.engage_takeover(
        loop.ctx, refusal=str(exc), where="loop",
        model=ref.name or ref.model,
        refusing=(ref.endpoint, ref.model))
    if target is not None:
        mediafallback.media_preflight(loop, target[1])
    return target

def _handle_refusal(loop, completion, chain, ref, attempt: int,
                    refstate: dict) -> tuple[tuple | None, bool]:
    """A classifier refusal (stop_reason in REFUSAL_STOPS — an HTTP 200, content usually
    empty, stop_details naming the category) — or its transport twin, a refusal the gateway
    forwarded as a 400 (_recover_transport's net, which engages here's latch and helper).
    Never blind-retried on the same model.

    A refusal-marked transcript error, then ONE takeover engage (engine/refusal.py): the
    refused TURN is re-driven on the routine's uncensored model and its output IS this turn's
    action. Only when no takeover can serve does the fallback chain advance, cooling the
    refused model for this run only (the failover registry is process-local). Chain
    exhausted: raises with the category named. Returns the pair to serve the turn on.
    """
    details = completion.stop_details or {}
    category = str(details.get("category") or "") or "unreported"
    explanation = str(details.get("explanation") or "")
    what = (f"{ref.name or ref.model} refused the turn "
            f"(stop_reason={completion.stop_reason}, category={category}"
            + (f": {explanation[:200]}" if explanation else "") + ")")
    loop.ctx.transcript.event("error", {
        "where": "endpoint", "attempt": attempt, "message": what,
        "refusal": {"category": category, "model": ref.name or ref.model,
                    **({"explanation": explanation[:500]} if explanation else {})}})
    if not refstate["takeover_tried"]:
        refstate["takeover_tried"] = True
        _, target = refusal.engage_takeover(
            loop.ctx, refusal=explanation or what, where="loop",
            model=ref.name or ref.model,
            refusing=(ref.endpoint, ref.model))
        if target is not None:
            # NOT cooling the refused model: the back-off's hand-back must return to the
            # REGULAR model when the window closes, not skip on to its fallbacks.
            return target, True
    # The refusal class is DECLARED, never matched back out of `what`.
    switched = _switch_to_fallback(
        loop, chain, ref,
        EndpointError(what, signal=errorsignal.ErrorSignal(engine="refusal")))
    if switched is not None:
        return switched, False
    raise EndpointError(
        f"{what}; no usable fallback model — configure `fallbacks:` on the catalog "
        f"model to survive classifier refusals")

def _intercept_refusal_finish(loop, candidate, ref, refstate: dict) -> tuple[bool, tuple | None]:
    """A finish whose summary reads as a CONTENT REFUSAL is not accepted
    as the turn's action: flag + arm the back-off episode; the refused turn is re-driven
    whole on the uncensored model when one can serve it (the returned target pair), else
    the turn is re-driven on the regular chain with the refusal named (True = the caller
    `continue`s). Anything else (an honest failure report, a non-finish action) returns
    (False, None) and is accepted normally. Latched via refstate so a model that keeps
    refusing eventually lands its finish honestly.

    `status` decides how hard we LOOK, never whether: a refusal also arrives as
    finish(status=ok), so the summary is always judged — but only a declared `failed` earns a
    classification subcall; `ok`/`partial` use the marker fast-path alone.
    """
    ctx = loop.ctx
    if not (isinstance(candidate, dict) and candidate.get("kind") == "finish"):
        return False, None
    summary = str(candidate.get("summary") or "")
    refused = (refusal.is_refusal(ctx, summary) if candidate.get("status") == "failed"
               else refusal.looks_like_refusal(summary))
    if not refused:
        return False, None
    refstate["takeover_tried"] = True
    _, target = refusal.engage_takeover(
        ctx, refusal=summary, where="loop",
        model=ref.name or ref.model,
        refusing=(ref.endpoint, ref.model))
    if target is not None:
        return True, target
    turndebris.append(loop, {"role": "assistant",
                             "content": json.dumps(candidate, ensure_ascii=False)},
                      {"role": "user", "content":
                       "That finish was a content refusal and was NOT accepted as this "
                       "turn's action. The refused request is being handled by another "
                       "model - do NOT finish-fail on its account; proceed with the "
                       "REMAINDER of the task without it."})
    return True, None

def _handle_empty(loop, completion, chain, ref,
                  attempt: int, refstate: dict) -> tuple | None:
    """One empty completion (no content, no parsed object) that is NOT a refusal — those
    divert to _handle_refusal before this. A provider hiccup gets a clean same-model retry
    (no poisoned context), but a hard-broken model keeps failing the same way, so the
    SECOND empty in one turn engages the failover chain exactly like a hard EndpointError
    (same-model blind retries can never fix it). Returns the switched chain entry, or
    None = plain same-model retry.
    """
    stop = completion.stop_reason
    # stop_details rides along VERBATIM so the transcript shows WHY the reply was empty.
    details = completion.stop_details or {}
    loop.ctx.transcript.event("error", {
        "where": "endpoint", "attempt": attempt,
        "message": "empty completion (no content/reasoning; "
                   f"stop_reason={stop or 'unreported'}"
                   + (f", stop_details={details}" if details else "") + ")"})
    refstate["empty"] += 1
    if refstate["empty"] >= 2:
        failure = EndpointError(
            f"empty completion x{refstate['empty']} (stop_reason={stop or 'unreported'})",
            signal=errorsignal.ErrorSignal(engine="empty"))   # declared, not re-parsed
        switched = _switch_to_fallback(loop, chain, ref, failure)
        if switched is not None:
            refstate["empty"] = 0
            return switched
        # chain exhausted (or none configured): the caller keeps the pre-failover
        # behavior — remaining attempts run schema-free
    return None

def _log_chain_exhausted(loop, chain, failed_ref, exc: EndpointError) -> None:
    """A role's WHOLE chain is gone — every member failed hard or is cooling.

    The run records its own failure; this files the FLEET fact to the health stream, which
    nothing else shows. Keyed by the chain HEAD (what a sweep groups by), with the models as
    structured fields, not prose in `detail`. Best-effort: health logging never blocks a run.
    """
    head = chain[0][1] if chain else failed_ref
    ctx = loop.ctx
    # WHICH members were unusable, read at the moment the chain gave up. Without it the event
    # says "failed hard or is cooling" and the two cases read identically: a chain that was
    # genuinely all down, and one abandoned forward past a member whose cooldown had already
    # lapsed (measured across the fleet: 13 of 23 exhaustions in ten days left a member with
    # an expired mark behind the serving one). `recovered` is the count a sweep can group on
    # without parsing the list.
    #
    # What a non-zero count MEANS changed with the last-resort reach-back
    # (endpoints/failover._last_resort): a member whose mark lapsed and whose failure was not
    # durable is now taken rather than skipped, so a chain only reports itself exhausted when
    # nothing behind it is reachable. A member still counted here is one the reach-back
    # deliberately refused — its `durable` flag in the list says so — or one forward of the
    # failure that was never reachable in the first place. A recurring non-zero count with no
    # durable member beside it is therefore a defect report, not the known shortfall it used
    # to be.
    state = failover.chain_state(chain)
    recovered = sum(1 for m in state if not m["cooling"] and m["name"] != (
        failed_ref.name or failed_ref.model))
    log_health_event(
        ctx.server.routines_home, "model_chain_exhausted",
        routine=ctx.routine.slug, run_id=ctx.run_id,
        detail=(f"every model in {head.name or head.model}'s fallback chain failed or is "
                f"cooling; last was {failed_ref.name or failed_ref.model}: {str(exc)[:200]}"),
        model=head.name or head.model,
        last_model=failed_ref.name or failed_ref.model,
        cooldown_s=failover.COOLDOWN_S,
        chain_members=state,
        not_cooling=recovered)


def _reached_back(chain, failed_ref, new_ref) -> bool:
    """Whether this switch moved UP the chain — the last-resort reach-back, not a step down.

    Read off the chain's own order by catalog name (the identity the chain dedups by), so the
    record states what happened rather than restating what was intended. A name the chain does
    not carry reads as a forward switch: the ordinary case must never be mislabelled.
    """
    names = [ref.name for _, ref in chain]
    try:
        return names.index(new_ref.name) < names.index(failed_ref.name)
    except ValueError:
        return False


def _switch_to_fallback(loop, chain, failed_ref, exc: EndpointError):
    """The picked model failed hard mid-turn (its adapter's transport retries are already
    exhausted, or it kept returning empty completions). Advance to the next chain member
    not in cooldown — or, when nothing forward is left, BACK to a member whose cooldown has
    lapsed and whose failure was not durable, which is the only alternative to killing the run
    (endpoints/failover._last_resort) — and log the switch VISIBLY: a transcript `error` event whose
    `failover` payload names both models — so the run records which model serves from here
    (status.json follows via ctx.main_model). None = chain exhausted. What the SUBSTITUTED
    model is told about its situation is `engine/substitution.py`, hence `chain` travels there.

    The abandoned model is marked cooling HERE: InstrumentedEndpoint only cools
    retryable-class transport failures, and a deterministic error or empty-reply pattern is
    visible only at this seam.
    """
    # `durable`: a failure whose refusal outlasts the cooldown (a spent allowance, an unpayable
    # account, a rejected credential) must stay unreachable even to the last-resort reach-back,
    # whose whole premise is that an expired mark means the member may serve again.
    failover.mark_failed(failed_ref.endpoint, failed_ref.model,
                         cooldown_s=failover.cooldown_for(exc),
                         durable=failover.durable_for(exc))
    # The FIRST failure, kept once and never overwritten: if the whole chain dies, the last
    # rung's error is the least actionable one.
    if not loop.ctx.first_failover_cause:
        loop.ctx.first_failover_cause = (
            f"{failed_ref.endpoint}/{failed_ref.model}: {str(exc)[:200]}")
    nxt = failover.next_after(chain, failed_ref, **_turn_needs(loop))
    if nxt is None:
        _log_chain_exhausted(loop, chain, failed_ref, exc)
        return None
    _, n_ref = nxt
    loop.ctx.failover_rungs += 1
    # A reach-back is the ONE switch that moves UP the chain (failover._last_resort), taken
    # only when the alternative was reporting the chain exhausted. It is marked, because
    # "failing over to" reads as a step down and because a reader comparing this against the
    # forward-only rule needs to see which of the two happened. Absent on a forward switch, so
    # the ordinary payload keeps its three keys.
    back = _reached_back(chain, failed_ref, n_ref)
    loop.ctx.transcript.event("error", {
        "where": "endpoint",
        "message": (f"{failed_ref.name or failed_ref.model} failed hard: {str(exc)[:300]} "
                    + (f"— nothing left down the chain; reaching BACK to "
                       f"{n_ref.name or n_ref.model}, whose cooldown has lapsed, rather than "
                       f"reporting the chain exhausted"
                       if back else
                       f"— failing over to {n_ref.name or n_ref.model}")),
        "failover": {"from": failed_ref.name, "to": n_ref.name,
                     "cooldown_s": failover.COOLDOWN_S,
                     **({"last_resort": True} if back else {})}})
    _log_failover(loop, chain, failed_ref, n_ref, exc)
    substitution.announce(loop, chain, failed_ref, n_ref, exc)
    return nxt


def _log_failover(loop, chain, failed_ref, new_ref, exc: EndpointError) -> None:
    """A switch reached the FLEET stream, not only this run's transcript.

    A run that fails over finishes `ok`, so nothing downstream would say the primary stopped
    serving; `model_chain_exhausted` fires only when the last rung dies too. Keyed by the
    chain HEAD; `from_model`/`to_model`/`reason` are structured fields, not prose in `detail`.
    Best-effort: health logging never blocks a run.
    """
    head = chain[0][1] if chain else failed_ref
    ctx = loop.ctx
    log_health_event(
        ctx.server.routines_home, "model_failover",
        routine=ctx.routine.slug, run_id=ctx.run_id,
        detail=(f"{failed_ref.name or failed_ref.model} failed hard, serving from "
                f"{new_ref.name or new_ref.model} instead: {str(exc)[:200]}"),
        model=head.name or head.model,
        from_model=failed_ref.name or failed_ref.model,
        to_model=new_ref.name or new_ref.model,
        reason=_failover_reason(exc))
