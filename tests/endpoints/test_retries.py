"""What is sent again, how long it waits and what is said meanwhile: the one retry loop every adapter
calls through, and the classification that decides whether an answer is worth another try.
"""

from __future__ import annotations

import httpx
import pytest

import rsched.endpoints.wire.openai_compat as oai_mod
from http_replies import MESSAGES, FakeResponse
from rsched.config import EndpointConfig
from rsched.endpoints.base import EndpointError
from rsched.endpoints.transport import (
    CONNECT_TIMEOUT,
    RETRY_AFTER_CAP_S,
    UNREACHABLE_PATIENCE,
    UNREACHABLE_STEP,
    post_json,
    raise_for_status,
    reporting_attempts,
    retry_base_delay,
    with_retries,
)
from rsched.endpoints.wire.openai_compat import OpenAICompatEndpoint

CONCURRENCY_402 = (
    '{"error":{"message":"This request would exceed your available credits given your '
    'current in-flight requests. Retry after in-flight requests settle, or add credits.",'
    '"code":402,"metadata":{"limit_source":"openrouter_credits"}}}')

OUT_OF_CREDIT_402 = (
    '{"error":{"message":"This request requires more credits, or fewer max_tokens. You '
    'requested up to 16384 tokens, but can only afford 9590. To increase, visit '
    'https://openrouter.ai/settings/credits and add more credits","code":402}}')


def openai_endpoint() -> OpenAICompatEndpoint:
    return OpenAICompatEndpoint(EndpointConfig(name="prov", kind="openai",
                                               base_url="http://x/v1", api_key="k"))


def test_the_retry_unit_is_read_per_call_and_defaults_to_a_second(monkeypatch):
    """Every backoff in the system is a multiple of this one figure, which the suite zeroes."""
    monkeypatch.setenv("RSCHED_RETRY_BASE_DELAY", "0.25")
    assert retry_base_delay() == 0.25
    monkeypatch.delenv("RSCHED_RETRY_BASE_DELAY")
    assert retry_base_delay() == 1.0


def test_with_retries_backoff(monkeypatch):
    monkeypatch.delenv("RSCHED_RETRY_BASE_DELAY", raising=False)  # pin the PRODUCTION delays
    sleeps = []
    monkeypatch.setattr("time.sleep", sleeps.append)
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise EndpointError("boom", retryable=True)
        return "ok"

    assert with_retries(flaky) == "ok" and len(calls) == 3
    assert sleeps == [1, 2]                               # exponential backoff preserved
    with pytest.raises(EndpointError):
        with_retries(lambda: (_ for _ in ()).throw(EndpointError("fatal")))
    assert sleeps == [1, 2]                               # non-retryable: no extra attempts


def test_retry_after_hint_honored_and_capped(monkeypatch):
    """A 429 carrying Retry-After is waited exactly that long, capped, rather than the generic
    exponential: a rate limit asking for a longer pause would otherwise exhaust the retries and
    fail over early."""
    monkeypatch.delenv("RSCHED_RETRY_BASE_DELAY", raising=False)  # production delays
    # raise_for_status parses the header onto the error
    with pytest.raises(EndpointError) as ei:
        raise_for_status(FakeResponse(429, text="slow down", headers={"retry-after": "12"}), "prov")
    assert ei.value.retryable and ei.value.retry_after == 12.0

    # with_retries waits the hint, capped
    sleeps = []
    monkeypatch.setattr("time.sleep", sleeps.append)
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise EndpointError("429", retryable=True,
                                retry_after=100.0 if len(calls) == 1 else 8.0)
        return "ok"

    assert with_retries(flaky) == "ok" and len(calls) == 3
    # first wait capped to the ceiling, second honored verbatim
    assert sleeps == [RETRY_AFTER_CAP_S, 8.0]

    # no hint → the generic exponential still applies
    sleeps.clear()
    calls.clear()

    def flaky_nohint():
        calls.append(1)
        if len(calls) < 3:
            raise EndpointError("boom", retryable=True)
        return "ok"

    assert with_retries(flaky_nohint) == "ok"
    assert sleeps == [1, 2]


def test_a_refused_connection_is_waited_out_not_failed_over(monkeypatch):
    """Every rung of a chain may sit behind one gateway, so a restart of it fails them all: a
    refused connection, where nothing was received, is retried for UNREACHABLE_PATIENCE with
    each wait capped at UNREACHABLE_STEP. Any other retryable error keeps its three tries."""
    monkeypatch.delenv("RSCHED_RETRY_BASE_DELAY", raising=False)  # production units
    clock = [0.0]
    monkeypatch.setattr("time.sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    monkeypatch.setattr("time.monotonic", lambda: clock[0])
    calls = []

    def refused(*_a, **_k):
        calls.append(1)
        if clock[0] < 14:                 # the gateway is down for its restart
            raise httpx.ConnectError("[Errno 111] Connection refused")
        return httpx.Response(200, json={})

    monkeypatch.setattr(httpx, "post", refused)
    resp = with_retries(lambda: post_json("http://gw", {}, None, 5, name="otari"))
    assert resp.status_code == 200 and len(calls) > 3
    # a gateway that never comes back is given up on after the patience window
    monkeypatch.setattr(httpx, "post", lambda *_a, **_k: (_ for _ in ()).throw(
        httpx.ConnectError("refused")))
    clock[0] = 0.0
    with pytest.raises(EndpointError) as ei:
        with_retries(lambda: post_json("http://gw", {}, None, 5, name="otari"))
    assert ei.value.unreachable and UNREACHABLE_PATIENCE <= clock[0] \
        <= UNREACHABLE_PATIENCE + UNREACHABLE_STEP


def test_a_402_about_in_flight_requests_is_retryable():
    """The provider itself names waiting as the remedy, so the request never got a verdict and
    sending it again can work."""
    with pytest.raises(EndpointError) as exc:
        raise_for_status(FakeResponse(402, text=CONCURRENCY_402), "OpenRouter")
    assert exc.value.retryable, "a 402 that says 'retry after in-flight requests settle' is transient"
    assert not exc.value.auth


def test_a_402_about_insufficient_credit_stays_fatal():
    """The discriminator is the body: an account that cannot afford the request will not afford it
    one second later."""
    with pytest.raises(EndpointError) as exc:
        raise_for_status(FakeResponse(402, text=OUT_OF_CREDIT_402), "OpenRouter")
    assert not exc.value.retryable, "an out-of-credit 402 must not be retried"


def test_each_status_is_auth_retryable_or_fatal():
    """One classifier serves every adapter: auth is auth and never retried, an unverdicted status
    is retryable, 200 raises nothing and any other 4xx is fatal."""
    for status in (401, 403):
        with pytest.raises(EndpointError) as exc:
            raise_for_status(FakeResponse(status, text="nope"), "prov")
        assert exc.value.auth and not exc.value.retryable
    for status in (408, 409, 429, 500, 503, 529):
        with pytest.raises(EndpointError) as exc:
            raise_for_status(FakeResponse(status, text="later"), "prov")
        assert exc.value.retryable
    with pytest.raises(EndpointError) as exc:
        raise_for_status(FakeResponse(404, text="gone"), "prov")
    assert not exc.value.retryable and not exc.value.auth
    assert raise_for_status(FakeResponse(200, text="ok"), "prov") is None


@pytest.mark.parametrize("status", [408, 409])
def test_transient_statuses_are_retried_not_failed_over(status, monkeypatch):
    """408 and 409 mean the request never got a verdict, the same set both provider SDKs retry:
    classed fatal, a transient spends a model switch and cools a healthy provider."""
    monkeypatch.setattr("time.sleep", lambda s: None)
    calls = []

    def fake_post(url, json=None, headers=None, timeout=None):
        calls.append(1)
        return FakeResponse(status_code=status, text="stream closed before completion")

    monkeypatch.setattr(oai_mod.httpx, "post", fake_post)
    with pytest.raises(EndpointError) as exc:
        openai_endpoint().complete(MESSAGES, model="m")
    assert exc.value.retryable and len(calls) == 3       # went through the retry wrapper


def test_connect_timeout_is_far_tighter_than_the_answer_timeout(monkeypatch):
    """httpx applies a scalar timeout to EVERY phase, so one long value would let a host that never
    answers hold a turn for its whole length on every try. Reaching the host is bounded apart
    from waiting for the answer."""
    seen = {}

    def fake_post(url, json=None, headers=None, timeout=None):
        seen["timeout"] = timeout
        return FakeResponse(payload={"choices": [{"message": {"content": "x"}}]})

    monkeypatch.setattr(oai_mod.httpx, "post", fake_post)
    openai_endpoint().complete(MESSAGES, model="m", timeout=600)
    assert seen["timeout"].connect == 10.0
    assert seen["timeout"].read == 600


def _flaky(n_failures: int, exc=None):
    """A call that fails `n_failures` times with a retryable error, then returns "ok"."""
    calls: list[int] = []

    def fn():
        calls.append(1)
        if len(calls) <= n_failures:
            raise exc or EndpointError("boom", retryable=True)
        return "ok"

    return fn, calls


def test_each_boundary_is_reported_from_inside_the_loop(monkeypatch):
    """One report per boundary, carrying the attempt that failed, the total allowed, what ended
    it and how long the loop will wait — the four facts the dock had no way to know."""
    monkeypatch.delenv("RSCHED_RETRY_BASE_DELAY", raising=False)  # pin the PRODUCTION schedule
    monkeypatch.setattr("time.sleep", lambda s: None)
    seen: list[tuple] = []

    fn, calls = _flaky(2)
    with reporting_attempts(lambda attempt, tries, error, retry_in:
                            seen.append((attempt, tries, str(error), retry_in))):
        assert with_retries(fn) == "ok"
    assert len(calls) == 3
    assert [(a, t) for a, t, _e, _s in seen] == [(1, 3), (2, 3)]
    assert all("boom" in e for _a, _t, e, _s in seen)
    assert [s for *_rest, s in seen] == [1.0, 2.0]          # the loop's real exponential waits


def test_an_exhausted_loop_reports_every_boundary_but_not_the_last_failure(monkeypatch):
    """The terminal failure is the wrapper's to record (it already does, as `failed`): the loop
    reports only the boundaries it is about to sleep through, so nothing is recorded twice."""
    monkeypatch.setattr("time.sleep", lambda s: None)
    seen: list[int] = []
    fn, calls = _flaky(9)
    with reporting_attempts(lambda attempt, tries, error, retry_in: seen.append(attempt)), \
            pytest.raises(EndpointError, match="boom"):
        with_retries(fn)
    assert len(calls) == 3 and seen == [1, 2]


def test_a_non_retryable_error_reports_no_boundary(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    seen: list[int] = []
    with reporting_attempts(lambda attempt, tries, error, retry_in: seen.append(attempt)), \
            pytest.raises(EndpointError):
        with_retries(lambda: (_ for _ in ()).throw(EndpointError("fatal")))
    assert seen == []


def test_no_reporter_is_the_default_and_a_broken_one_never_breaks_the_call(monkeypatch):
    """Recording is strictly out-of-band: with no reporter installed the loop runs all the same,
    and a reporter that raises is swallowed."""
    monkeypatch.setattr("time.sleep", lambda s: None)
    fn, calls = _flaky(1)
    assert with_retries(fn) == "ok" and len(calls) == 2      # nothing installed

    fn2, calls2 = _flaky(1)
    with reporting_attempts(lambda *_a: (_ for _ in ()).throw(RuntimeError("reporter down"))):
        assert with_retries(fn2) == "ok"
    assert len(calls2) == 2


def test_the_reporter_does_not_leak_out_of_its_scope(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    seen: list[int] = []
    with reporting_attempts(lambda attempt, *_rest: seen.append(attempt)):
        pass
    fn, _calls = _flaky(1)
    assert with_retries(fn) == "ok"
    assert seen == [], "the reporter outlived its context"


def test_a_read_timeout_names_the_bound_it_hit(monkeypatch):
    """`httpx.ReadTimeout` carries an empty message, so the error names the bound itself: the
    attempt record is only as useful as this string."""
    def boom(*_a, **_kw):
        raise httpx.ReadTimeout("")

    monkeypatch.setattr(httpx, "post", boom)
    with pytest.raises(EndpointError) as ei:
        post_json("http://x/y", {}, None, 600, name="claude-proxy")
    msg = str(ei.value)
    assert ei.value.retryable
    assert "600" in msg and "read timeout" in msg.lower(), msg
    assert msg.strip() != "claude-proxy:", "the cause is still invisible"


def test_a_connect_timeout_names_the_connect_bound(monkeypatch):
    def boom(*_a, **_kw):
        raise httpx.ConnectTimeout("timed out")

    monkeypatch.setattr(httpx, "post", boom)
    with pytest.raises(EndpointError) as ei:
        post_json("http://x/y", {}, None, 600, name="prov")
    msg = str(ei.value)
    assert f"{CONNECT_TIMEOUT:g}" in msg and "connect" in msg.lower(), msg
    assert "600" not in msg, f"the answer bound is not what a connect timeout hit: {msg}"


def test_an_ordinary_transport_error_keeps_its_own_words(monkeypatch):
    def boom(*_a, **_kw):
        raise httpx.ConnectError("All connection attempts failed")

    monkeypatch.setattr(httpx, "post", boom)
    with pytest.raises(EndpointError, match="All connection attempts failed"):
        post_json("http://x/y", {}, None, 600, name="prov")
