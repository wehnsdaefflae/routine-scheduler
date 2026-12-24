"""How an adapter reaches its provider: one JSON POST, the status classifier, and the retry loop
with its report seam.

A provider that was never reached and a status that carries no verdict are RETRYABLE; anything
else propagates at once. Reaching the host is bounded apart from, and far tighter than, the
answer. Only the loop knows an attempt ended, so it reports each retry boundary to the reporter
`reporting_attempts` installed for the call — and a reporter that raises never breaks the call.
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Callable, Iterator
from contextvars import ContextVar

import httpx
from tenacity import RetryCallState, Retrying, retry_if_exception, wait_exponential

from . import errorsignal
from .base import EndpointError

#: The TCP/TLS handshake bound, apart from the time a model may spend thinking: a connect that
#: has not completed in ten seconds is not slow, it is gone.
CONNECT_TIMEOUT = 10.0
#: The longest a server-sent Retry-After is honoured, so one rate-limited attempt cannot pause a
#: run for longer.
RETRY_AFTER_CAP_S = 30.0
#: A REFUSED connection is retried this long, at most STEP between tries (`retry_base_delay`
#: units): a gateway restarting is waited out rather than failed over.
UNREACHABLE_PATIENCE, UNREACHABLE_STEP = 120.0, 10.0
#: Attempts per call before the last retryable error is re-raised.
RETRY_TRIES = 3

#: (attempt that just failed, attempts allowed, the error that ended it, seconds until the next)
Reporter = Callable[[int, int, BaseException, float], None]

_reporter: ContextVar[Reporter | None] = ContextVar("llm_attempt_reporter", default=None)


def post_json(url: str, body: dict, headers: dict | None, timeout: int,
              *, name: str) -> httpx.Response:
    """POST a JSON body. `timeout` bounds the ANSWER; reaching the host is `CONNECT_TIMEOUT`.

    A network-level failure is always retryable; classifying a status is the caller's
    (`raise_for_status`).
    """
    try:
        return httpx.post(url, json=body, headers=headers,
                          timeout=httpx.Timeout(timeout, connect=CONNECT_TIMEOUT))
    except httpx.HTTPError as exc:
        raise EndpointError(f"{name}: {_transport_cause(exc, timeout)}", retryable=True,
                            unreachable=isinstance(exc, httpx.ConnectError)) from exc


def _transport_cause(exc: httpx.HTTPError, timeout: float) -> str:
    """What ended the attempt, in words: httpx's timeout exceptions carry an empty message, and
    a timeout needs naming — which clock ran out, and what it was set to.
    """
    if isinstance(exc, httpx.ConnectTimeout):
        return f"connect timeout after {CONNECT_TIMEOUT:g}s (the host never answered)"
    if isinstance(exc, httpx.ReadTimeout):
        return f"read timeout after {timeout:g}s (connected, but no reply within the bound)"
    if isinstance(exc, httpx.TimeoutException):
        kind = type(exc).__name__.removesuffix("Timeout").lower() or "transport"
        return f"{kind} timeout after {timeout:g}s"
    return str(exc).strip() or type(exc).__name__


def raise_for_status(resp: httpx.Response, name: str) -> None:
    """Raise the `EndpointError` a non-200 answer is: 401/403 auth-flagged, an unverdicted
    status retryable (`errorsignal.retryable`), any other fatal.

    The signal is read HERE from the whole body, because the message keeps only its first 300
    characters.
    """
    if resp.status_code == 200:
        return
    msg = f"{name}: HTTP {resp.status_code}: {resp.text[:300]}"
    signal = errorsignal.from_body(resp.status_code, resp.text)
    if resp.status_code in (401, 403):
        raise EndpointError(msg, auth=True, signal=signal)
    if errorsignal.retryable(signal):
        raise EndpointError(msg, retryable=True, signal=signal,
                            retry_after=errorsignal.retry_after_seconds(resp.headers))
    raise EndpointError(msg, signal=signal)


def json_or_raise(resp: httpx.Response, name: str) -> dict:
    """The body as JSON. A 2xx with a garbled body (a truncated stream, a proxy in the way) is a
    transport fault, raised retryable so the retry loop sees it.
    """
    try:
        return resp.json()
    except ValueError as exc:
        raise EndpointError(
            f"{name}: HTTP {resp.status_code} with unparseable JSON body: {resp.text[:300]}",
            retryable=True,
        ) from exc


def retry_base_delay() -> float:
    """The unit of every retry backoff in the system, read PER CALL from
    RSCHED_RETRY_BASE_DELAY (default 1.0). The suite zeroes it, so this is its only reader.
    """
    return float(os.environ.get("RSCHED_RETRY_BASE_DELAY", "1.0"))


@contextlib.contextmanager
def reporting_attempts(reporter: Reporter) -> Iterator[None]:
    """Install `reporter` for the block, in this context only — parallel child-run threads each
    report to their own call.
    """
    token = _reporter.set(reporter)
    try:
        yield
    finally:
        _reporter.reset(token)


def _report_boundary(attempt: int, tries: int, error: BaseException, retry_in: float) -> None:
    reporter = _reporter.get()
    if reporter is not None:
        with contextlib.suppress(Exception):
            reporter(attempt, tries, error, retry_in)


def _failure(state: RetryCallState) -> BaseException | None:
    return state.outcome.exception() if state.outcome else None


def with_retries[T](fn: Callable[[], T]) -> T:
    """Run `fn`, retrying an `EndpointError(retryable=True)` with exponential backoff, at most
    `RETRY_TRIES` attempts; the last error is re-raised as it was.

    A 429's Retry-After is waited exactly (capped), and a refused connection is retried for
    `UNREACHABLE_PATIENCE` whatever the attempt count. Each boundary is reported before the
    sleep; the terminal failure is not — it is the call's own `failed` record.
    """
    base_delay = retry_base_delay()
    exponential = wait_exponential(multiplier=base_delay)

    def before_sleep(state: RetryCallState) -> None:
        if (exc := _failure(state)) is not None:
            _report_boundary(state.attempt_number, RETRY_TRIES, exc,
                             float(state.upcoming_sleep or 0.0))

    def wait(state: RetryCallState) -> float:
        exc = _failure(state)
        hint = getattr(exc, "retry_after", None)
        if hint and base_delay:        # a zeroed unit (the suite's clock) skips the hint too
            return min(float(hint), RETRY_AFTER_CAP_S)
        if getattr(exc, "unreachable", False):
            return min(exponential(state), UNREACHABLE_STEP * base_delay)
        return exponential(state)

    def stop(state: RetryCallState) -> bool:
        patient = getattr(_failure(state), "unreachable", False) and \
            (state.seconds_since_start or 0.0) < UNREACHABLE_PATIENCE * base_delay
        return not patient and state.attempt_number >= RETRY_TRIES

    return Retrying(
        retry=retry_if_exception(lambda e: isinstance(e, EndpointError) and e.retryable),
        stop=stop,
        wait=wait,
        before_sleep=before_sleep,
        reraise=True,
    )(fn)
