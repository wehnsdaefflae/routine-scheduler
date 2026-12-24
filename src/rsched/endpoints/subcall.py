"""The engine's OWN model subcalls — one route, so silence cannot be accepted by omission.

A subcall is any completion the engine buys for itself rather than for a run's turn: a
decompose, a refusal classification, an endpoint probe, a playbook distillation, a
conversation's auto-label. Every one of them resolved an endpoint and a `ModelRef` and then
hand-assembled the SAME four ref-derived keywords, which is how the readers drifted apart:
a reply that came back EMPTY raised in some of them, was reported as "malformed" in others,
and in the rest was read as an answer (F921 — the class, not one site).

So the forwarding is not the point; the DECLARATION is. A caller passes `allow_empty` or it
does not, and a caller that says nothing gets `EmptyReplyError` rather than a `Completion` holding
nothing. The failure is an `EndpointError` of the engine's own `empty` class — the vocabulary
`engine/models/degrade.py` already uses for a silent turn — because that is what every one of these
callers already handles: the classifier fails open, the distiller re-raises a non-retryable
error, the probe answers `ok: false`. A caller that WANTS the empty reply (one measuring the
transport itself) asks for it in as many words.

Deliberately NOT here: failover, retry and schema repair. Those are policies their callers
own and differ on, and a route that folded them in would make one site's recovery another
site's surprise.
"""

from __future__ import annotations

from rsched.config import ModelRef

from . import errorsignal
from .base import DEFAULT_TIMEOUT, Completion, EndpointError, Message


class EmptyReplyError(EndpointError):
    """The model ANSWERED WITH NOTHING on a subcall whose caller did not allow that.

    An `EndpointError` so the callers' existing handlers cover it, and declared
    `retryable=False` because no reworded prompt and no second attempt fixes a model that
    said nothing — `signal` carries the engine's `empty` class for the health stream.
    """

    def __init__(self, ref: ModelRef, purpose: str, completion: Completion):
        super().__init__(
            f"{ref.endpoint}/{ref.model} returned an EMPTY completion for {purpose!r} "
            f"(stop_reason={completion.stop_reason or 'unreported'})",
            retryable=False, signal=errorsignal.ErrorSignal(engine="empty"))
        self.completion = completion


def subcall(endpoint, ref: ModelRef, messages: list[Message], *,
            purpose: str, kind: str, schema: dict | None = None,
            timeout: int = DEFAULT_TIMEOUT, max_tokens: int | None = None,
            allow_empty: bool = False) -> Completion:
    """One engine subcall on `ref`, with the resolved ModelRef's own options forwarded.

    `max_tokens` overrides the ref's resolved cap for a caller that budgets its own (a
    decompose sizing one stage's reply); everything else comes off the ref, so a model's
    effort and temperature cannot be dropped by a caller that simply forgot the keyword.
    Returns the `Completion`; raises `EmptyReplyError` unless `allow_empty`.
    """
    completion = endpoint.complete(messages, model=ref.model, schema=schema,
                                   effort=ref.effort, temperature=ref.temperature,
                                   max_tokens=max_tokens if max_tokens is not None
                                   else ref.max_tokens,
                                   timeout=timeout, purpose=purpose, kind=kind)
    if not allow_empty and completion.is_empty():
        raise EmptyReplyError(ref, purpose, completion)
    return completion
