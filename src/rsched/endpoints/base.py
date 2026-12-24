"""The types every model transport shares: a message, a completion, the one error, and the
adapter protocol.

An adapter is a TRANSPORT: one stateless request in, one whole `Completion` out — no streaming,
no state, no tools, never a second harness. A failure is an `EndpointError` carrying what the
provider DECLARED (`errorsignal`), so no caller has to match sentences in a message.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from . import errorsignal

#: `{"role": "system" | "user" | "assistant", "content": str}`, plus an OPTIONAL `media` list
#: for native input: `[{"path": <abs file>, "media_type": <mime>}]`
#: (`media_types.MEDIA_MODALITIES`). `content` is always a str; only a multimodal adapter reads
#: `media`, at send time.
Message = dict

#: Seconds a model may spend on one answer.
DEFAULT_TIMEOUT = 600


class EndpointError(Exception):
    """A transport failure.

    `retryable` feeds the retry loop (`transport.with_retries`); `unreachable` marks a REFUSED
    connection, which that loop waits out; `auth` lets the console say "check the key";
    `retry_after` is a 429's hint in seconds; `signal` is what the failure declared — read it
    with `errorsignal.of`, never from the message, which keeps only the body's first characters.
    """

    def __init__(self, message: str, *, retryable: bool = False, auth: bool = False,
                 retry_after: float | None = None, unreachable: bool = False,
                 signal: errorsignal.ErrorSignal | None = None):
        super().__init__(message)
        self.retryable = retryable
        self.unreachable = unreachable
        self.auth = auth
        self.retry_after = retry_after
        self.signal = signal


@dataclass
class Completion:
    """One whole model reply.

    `usage` is a reading in `usage.py`'s vocabulary. `stop_reason` is the provider's own word,
    "" when unreported; the engine tells a refusal from a hiccup by it and never branches on
    `stop_details`, which is diagnostic.
    """

    text: str                     # raw reply text ("" when only parsed content came back)
    parsed: dict | None = None    # the object from the endpoint's native schema mode, if any
    # The schema'd objects a reply carried AFTER `parsed`, in wire order (a reply chaining
    # several calls). The engine runs them after `parsed`, so none may be dropped.
    parsed_rest: list[dict] = field(default_factory=list)
    usage: dict = field(default_factory=lambda: {"in": 0, "out": 0})
    provider: str = ""            # the serving provider behind an aggregator, when reported
    stop_reason: str = ""
    # The provider's detail on why it stopped ({category, explanation, ...}). The Anthropic
    # adapter adds `unread` (the block types of an unreadable reply) and `forced_reask`.
    stop_details: dict = field(default_factory=dict)

    def is_empty(self) -> bool:
        """Whether the model answered with NOTHING: no text, no parsed object, no chained ones.

        The one predicate for it, because a blank reply and a silent refusal look alike and
        every reader has to tell both from an answer. A reply whose first object is absent
        while a later one arrived is not empty.
        """
        return (not (self.text or "").strip()
                and self.parsed is None and not self.parsed_rest)


class ChatEndpoint(Protocol):
    """What every adapter implements. Caching is the PROVIDER's, earned by the engine's
    byte-stable prefix; the model's window rides the resolved `ModelRef`, since one endpoint
    serves many models.
    """

    name: str

    def complete(
        self,
        messages: list[Message],
        *,
        model: str,
        schema: dict | None = None,
        effort: str | None = None,
        max_tokens: int | None = None,
        timeout: int = DEFAULT_TIMEOUT,
        temperature: float | None = None,
        cacheable: bool = True,
    ) -> Completion: ...

    def supports_media(self, media_type: str, *, multimodal: bool, audio: bool,
                       video: bool) -> bool:
        """Whether a file of `media_type` may ride a message's `media` list NATIVELY, given the
        resolved model's modality bits. False sends it through the `vision` util instead. An
        adapter adds only its wire's own facts (`media_types.supports_media_type`).
        """
        ...
