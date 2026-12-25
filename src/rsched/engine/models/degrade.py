"""What happens to a turn that did not come back as an action: a transport failure, a refusal, or
an empty reply. Each is recovered from before it may end the run.

One question orders the recoveries: would another model, given this exact request, succeed? A
fault of the REQUEST travels to the next model with it, so it is repaired in place. A fault of
the ENDPOINT is the fallback chain's to absorb. A refusal goes to the routine's uncensored model
first, because the chain's members refuse the same content.
"""

from __future__ import annotations

import json

from rsched.endpoints import errorsignal, failover
from rsched.endpoints.base import EndpointError
from rsched.engine.files.mediafallback import apply_media_fallback
from rsched.engine.loop import turndebris

from . import overflow, refusal
from .fallback import fall_back
from .serving import Serving, adopt, refer_refusal

#: Empty replies in one turn before the model counts as broken: one is a provider hiccup, and a
#: broken model returns the same nothing to every retry.
_EMPTIES_BEFORE_FALLBACK = 2


def recover_transport(loop, serving: Serving, exc: EndpointError) -> None:
    """Leave `serving` ready for the next try after a completion call raised, or re-raise once
    nothing is left to try.
    """
    if overflow.shrink_window(loop, serving, exc) or overflow.shrink_prompt(loop, serving, exc):
        return
    if apply_media_fallback(loop, exc):
        # The images were at fault, not the endpoint: the same model reads their description.
        failover.clear(serving.ref.endpoint, serving.ref.model)
        adopt(loop, serving, (serving.endpoint, serving.ref))
        return
    if _is_forwarded_refusal(loop, serving, exc):
        serving.takeover_tried = True
        if refer_refusal(loop, serving, str(exc)):
            return
    if not fall_back(loop, serving, exc):
        raise exc


def _is_forwarded_refusal(loop, serving: Serving, exc: EndpointError) -> bool:
    """Whether a gateway forwarded a classifier refusal as a 400, the one shape in which no
    completion exists to carry a stop reason. The transport matches no phrases, so the prose
    detector judges the message the provider wrote.
    """
    return (not serving.takeover_tried and errorsignal.of(exc).status == 400
            and refusal.is_refusal(loop.ctx, str(exc)))


def handle_refusal(loop, serving: Serving, completion, *, attempt: int) -> None:
    """A classifier refusal (`refusal.REFUSAL_STOPS`): hand the turn over, or else move down the
    chain. Never retried on the same model. Raises, naming the category, when neither can serve.
    """
    details = completion.stop_details or {}
    category = str(details.get("category") or "") or "unreported"
    explanation = str(details.get("explanation") or "")
    what = (f"{serving.label} refused the turn "
            f"(stop_reason={completion.stop_reason}, category={category}"
            + (f": {explanation[:200]}" if explanation else "") + ")")
    loop.ctx.transcript.event("error", {
        "where": "endpoint", "attempt": attempt, "message": what,
        "refusal": {"category": category, "model": serving.label,
                    **({"explanation": explanation[:500]} if explanation else {})}})
    if not serving.takeover_tried:
        serving.takeover_tried = True
        # The refusing model is not cooled: when the back-off window closes the turn must return
        # to it, not skip on to its fallbacks.
        if refer_refusal(loop, serving, explanation or what):
            return
    if not fall_back(loop, serving, EndpointError(
            what, signal=errorsignal.ErrorSignal(engine="refusal"))):
        raise EndpointError(
            f"{what}; no usable fallback model — configure `fallbacks:` on the catalog "
            f"model to survive classifier refusals")


def intercept_refusal_finish(loop, serving: Serving, action: dict) -> bool:
    """Whether this valid action is a finish whose summary is a content refusal, and the turn must
    be driven again: on the uncensored model, or on the same one with the refusal named.

    The summary is judged whatever its `status`, because a refusal also arrives as an `ok`
    finish; only a declared `failed` is worth a classification call. Once per turn, so a model
    that keeps refusing lands its finish in the end.
    """
    if serving.takeover_tried or action.get("kind") != "finish":
        return False
    summary = str(action.get("summary") or "")
    refused = (refusal.is_refusal(loop.ctx, summary) if action.get("status") == "failed"
               else refusal.looks_like_refusal(summary))
    if not refused:
        return False
    serving.takeover_tried = True
    serving.keeps_episode = True
    if not refer_refusal(loop, serving, summary):
        turndebris.append(loop, {"role": "assistant",
                                 "content": json.dumps(action, ensure_ascii=False)},
                          {"role": "user", "content":
                           "That finish was a content refusal and was NOT accepted as this "
                           "turn's action. The refused request is being handled by another "
                           "model - do NOT finish-fail on its account; proceed with the "
                           "REMAINDER of the task without it."})
    return True


def intercept_prose_refusal(loop, serving: Serving, completion) -> bool:
    """Whether this unusable reply was a refusal in prose that the uncensored model now takes
    over. When none can, the reply keeps its ordinary schema correction.
    """
    if serving.takeover_tried or completion.parsed is not None:
        return False
    if not (refusal.is_prose(completion.text) and refusal.is_refusal(loop.ctx, completion.text)):
        return False
    serving.takeover_tried = refer_refusal(loop, serving, completion.text)
    return serving.takeover_tried


def handle_empty(loop, serving: Serving, completion, *, attempt: int) -> bool:
    """Record a reply with no content, and on the second in a row fall back. False leaves the same
    model to be asked again.
    """
    stop = completion.stop_reason or "unreported"
    details = completion.stop_details or {}
    loop.ctx.transcript.event("error", {
        "where": "endpoint", "attempt": attempt,
        "message": "empty completion (no content/reasoning; "
                   f"stop_reason={stop}"
                   + (f", stop_details={details}" if details else "") + ")"})
    serving.empties += 1
    if serving.empties < _EMPTIES_BEFORE_FALLBACK:
        return False
    if not fall_back(loop, serving, EndpointError(
            f"empty completion x{serving.empties} (stop_reason={stop})",
            signal=errorsignal.ErrorSignal(engine="empty"))):
        return False
    serving.empties = 0
    return True
