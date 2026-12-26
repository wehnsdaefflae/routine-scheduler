"""What a failure IS comes from what it declared — its status, its error object, or the engine's
own finding — and never from its prose, which may quote anything. Retry, the window and failover
all decide on that one reading (R3108)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from rsched.endpoints import errorsignal
from rsched.endpoints.base import EndpointError
from rsched.endpoints.transport import raise_for_status
from rsched.engine.models import fallback


def _raised(status_code: int, text: str) -> EndpointError:
    """What the transport raises for this response."""
    with pytest.raises(EndpointError) as exc:
        raise_for_status(SimpleNamespace(status_code=status_code, text=text, headers={}), "prov")
    return exc.value


@pytest.mark.parametrize(("error", "failure_class"), [
    (EndpointError('prov: HTTP 500: {"error":{"message":"the model refused the turn and returned '
                   'an empty completion","type":"server_error"}}'), "server"),
    (EndpointError("m refused the turn (stop_reason=refusal)",
                   signal=errorsignal.ErrorSignal(engine="refusal")), "refusal"),
    (EndpointError("empty completion x2", signal=errorsignal.ErrorSignal(engine="empty")),
     "empty"),
], ids=["a provider quoting the engine", "the engine's refusal", "the engine's empty reply"])
def test_a_failure_is_classed_by_what_declared_it(error, failure_class):
    """A refusal and a run of empty replies are the ENGINE's findings, so it declares them; a 500
    is a server fault whatever its body says."""
    assert fallback._failure_class(error) == failure_class


@pytest.mark.parametrize(("body", "retryable"), [
    ("payment required", True),
    (('{"error":{"message":"would exceed your available credits","code":402,'
     '"metadata":{"limit_source":"openrouter_credits"}}}'), True),
    (('{"error":{"message":"This request requires more credits, or fewer max_tokens. '
     'You requested up to 16384 tokens, but can only afford 9590","code":402}}'), False),
], ids=["a bare body", "a credit limit", "an empty account"])
def test_a_402_is_fatal_only_when_the_account_cannot_pay(body, retryable):
    """Credit held against requests in the air clears by waiting. A body that declares neither is
    retried: a wrong guess costs two sleeps, where a wrong FATAL ends the run."""
    assert _raised(402, body).retryable is retryable


def test_the_declared_code_survives_a_body_the_message_cut_short():
    """The error's text is an excerpt, so the signal is read off the whole body where it is
    raised; re-reading the text would lose it."""
    error = _raised(400, '{"error":{"message":"%s","code":"context_length_exceeded"}}' % ("x" * 400))
    assert error.signal.code == "context_length_exceeded"
    assert errorsignal.from_text(str(error)).code == ""
