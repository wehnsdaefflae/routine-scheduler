"""The engine's OWN model subcalls — one route, so silence cannot be accepted by omission.

A subcall is a completion the engine buys for itself rather than for a run's turn (a decompose,
a refusal classification, an auto-label). The resolved `ModelRef`'s options are forwarded here,
so no caller can drop one, and a reply holding nothing raises `EmptyReplyError` unless the
caller said `allow_empty`. Failover, retry and schema repair stay each caller's own policy.
"""

from __future__ import annotations

from typing import Protocol

from rsched.config import ModelRef

from . import errorsignal
from .base import DEFAULT_TIMEOUT, Completion, EndpointError, Message


class ObservedEndpoint(Protocol):
    """An endpoint as the registry hands it out: `complete` takes the call's `purpose` and
    `kind` for its records (`instrument.InstrumentedEndpoint`).
    """

    def complete(self, messages: list[Message], *, model: str, schema: dict | None = ...,
                 effort: str | None = ..., max_tokens: int | None = ..., timeout: int = ...,
                 temperature: float | None = ..., purpose: str | None = ...,
                 kind: str | None = ...) -> Completion: ...


class EmptyReplyError(EndpointError):
    """The model answered with NOTHING on a subcall whose caller did not allow that.

    An `EndpointError` so the callers' existing handlers cover it; not retryable, because no
    second attempt fixes a model that said nothing. Its signal carries the engine's `empty`
    class for the health stream.
    """

    def __init__(self, ref: ModelRef, purpose: str, completion: Completion):
        super().__init__(
            f"{ref.endpoint}/{ref.model} returned an EMPTY completion for {purpose!r} "
            f"(stop_reason={completion.stop_reason or 'unreported'})",
            retryable=False, signal=errorsignal.ErrorSignal(engine="empty"))


def subcall(endpoint: ObservedEndpoint, ref: ModelRef, messages: list[Message], *,
            purpose: str, kind: str, schema: dict | None = None,
            timeout: int = DEFAULT_TIMEOUT, max_tokens: int | None = None,
            allow_empty: bool = False) -> Completion:
    """One completion on `ref`, at the ref's own effort, temperature and output cap.

    `max_tokens` overrides the cap for a caller that budgets its own. Raises `EmptyReplyError`
    on an empty reply unless `allow_empty`.
    """
    completion = endpoint.complete(messages, model=ref.model, schema=schema,
                                   effort=ref.effort, temperature=ref.temperature,
                                   max_tokens=max_tokens if max_tokens is not None
                                   else ref.max_tokens,
                                   timeout=timeout, purpose=purpose, kind=kind)
    if not allow_empty and completion.is_empty():
        raise EmptyReplyError(ref, purpose, completion)
    return completion
