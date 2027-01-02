"""Where one request's time went: before the application, in it, or after it. The two phase layers
run on a clock the test moves, so every span is an exact number.
"""

from __future__ import annotations

import asyncio

import pytest

from rsched.web.diagnostics import phases as spans
from web_doubles import SteppedClock


@pytest.fixture
def clock(monkeypatch):
    clock = SteppedClock()
    monkeypatch.setattr(spans, "time", clock)
    return clock


def _scope(kind: str = "http") -> dict:
    return {"type": kind, "method": "GET", "path": "/api/health/blocked"}


def _serve(stack, scope: dict) -> list[dict]:
    """Run one ASGI app over `scope`; returns the messages it sent."""
    sent: list[dict] = []

    async def receive() -> dict:
        return {"type": "http.request", "more_body": False}

    async def send(message: dict) -> None:
        sent.append(message)

    asyncio.run(stack(scope, receive, send))
    return sent


def _application(clock, *, before: float = 0.0, between: float = 0.0, after: float = 0.0):
    """A handler that takes `before` seconds to answer, `between` its two body chunks, and `after`
    once the last one is out."""
    async def app(scope, receive, send):
        clock.advance(before)
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"x", "more_body": True})
        clock.advance(between)
        await send({"type": "http.response.body", "body": b"y", "more_body": False})
        clock.advance(after)
    return app


class SlowLayer:
    """A middleware between the two phase layers: `pre` seconds on the way in, and it holds each
    message for `write` seconds and the last one until the application has returned."""

    def __init__(self, inner, clock, *, pre: float = 0.0, write: float = 0.0):
        self.inner, self.clock, self.pre, self.write = inner, clock, pre, write

    async def __call__(self, scope, receive, send):
        self.clock.advance(self.pre)
        held: list[dict] = []

        async def hold(message):
            held.append(message)

        await self.inner(scope, receive, hold)
        for message in held:
            self.clock.advance(self.write)
            await send(message)


def test_the_three_spans_add_up_to_the_total(clock):
    """Queueing before the handler, the handler, and the write after it are told apart, which one
    elapsed number cannot do."""
    scope = _scope()
    app = _application(clock, before=0.4)
    _serve(spans.PhaseOuter(SlowLayer(spans.PhaseInner(app), clock, pre=2.0, write=0.1)), scope)
    assert spans.phases_of(scope) == {"pre_ms": 2000.0, "app_ms": 400.0, "send_ms": 300.0,
                                      "first_byte_ms": 2500.0, "total_ms": 2700.0}


@pytest.mark.parametrize(("app", "layer", "named"), [
    ({"before": 3.0}, {"pre": 0.1, "write": 0.1}, "app"),
    ({"before": 0.1}, {"pre": 3.0, "write": 0.1}, "pre"),
    ({"before": 0.1}, {"pre": 0.1, "write": 1.0}, "send"),
])
def test_the_wait_is_attributed_to_the_span_that_holds_it(clock, app, layer, named):
    scope = _scope()
    inner = spans.PhaseInner(_application(clock, **app))
    _serve(spans.PhaseOuter(SlowLayer(inner, clock, **layer)), scope)
    assert spans.dominant(spans.phases_of(scope)) == named


def test_the_first_byte_is_told_from_the_last(clock):
    """A body that trickles out is a slow write, not a slow answer."""
    scope = _scope()
    _serve(spans.PhaseOuter(_application(clock, before=0.2, between=5.0)), scope)
    assert spans.phases_of(scope) == {"first_byte_ms": 200.0, "total_ms": 5200.0}


def test_read_at_the_first_byte_the_app_span_is_known_and_the_send_span_is_not(clock):
    """The slow-request row is composed when the response starts, before the application has
    returned. Without a span up to the first byte the only one known would be `pre`, and every
    slow handler would be blamed on what runs before it."""
    scope, read = _scope(), []

    class Composer:
        def __init__(self, inner):
            self.inner = inner

        async def __call__(self, scope, receive, send):
            async def reading(message):
                if message["type"] == "http.response.start":
                    read.append(spans.phases_of(scope))
                await send(message)
            await self.inner(scope, receive, reading)

    app = spans.PhaseInner(_application(clock, before=3.0, after=1.0))
    _serve(Composer(spans.PhaseOuter(app)), scope)
    assert read == [{"pre_ms": 0.0, "app_ms": 3000.0, "first_byte_ms": 3000.0,
                     "total_ms": 3000.0}]
    assert spans.dominant(read[0], 3000.0) == "app"


def _header(sent: list[dict], name: str) -> str:
    """One header off the `http.response.start` message, or "" when it is not there."""
    start = next(m for m in sent if m["type"] == "http.response.start")
    return next((v.decode() for k, v in start["headers"] if k.decode().lower() == name), "")


def test_the_response_tells_the_browser_what_the_server_itself_measured(clock):
    """The browser knows how long the whole request took and how much was connection wait; only
    the server knows how much of the rest was its own. Both, and the queue wait is arithmetic."""
    scope = _scope()
    inner = spans.PhaseInner(_application(clock, before=0.4))
    sent = _serve(spans.PhaseOuter(SlowLayer(inner, clock, pre=2.0)), scope)
    assert _header(sent, "server-timing") == "pre;dur=2000.0, app;dur=400.0"


def test_the_header_is_set_at_the_first_byte_because_later_is_too_late(clock):
    """A header cannot be added once `http.response.start` has gone out, which is also the first
    moment the application span is known: the two constraints meet at exactly one message."""
    scope = _scope()
    inner = spans.PhaseInner(_application(clock, before=0.3, between=5.0))
    sent = _serve(spans.PhaseOuter(inner), scope)
    # `send` is still in the future at that message, so it is in no header — and the 5 s write
    # that follows never reaches the browser's server figure, only its own total.
    assert _header(sent, "server-timing") == "pre;dur=0.0, app;dur=300.0"
    body = [m for m in sent if m["type"] == "http.response.body"]
    assert body and all("headers" not in m for m in body)


def test_a_response_nobody_timed_carries_no_header_rather_than_a_zero():
    """A zero would read as a server that answered instantly, which is the opposite of unknown."""
    assert spans.server_timing(None) == ""
    assert spans.server_timing({}) == ""
    assert spans.server_timing({"send_ms": 9.0}) == ""     # after the header is already gone


@pytest.mark.parametrize("kind", ["websocket", "lifespan"])
def test_a_non_http_scope_is_passed_through_untimed(kind):
    """The live streams are websockets: a stamped one would read as a request hours long."""
    scope, seen = _scope(kind), []

    async def app(scope, receive, send):
        seen.append(scope)
        await send({"type": "noop"})

    assert _serve(spans.PhaseOuter(spans.PhaseInner(app)), scope) == [{"type": "noop"}]
    assert spans.KEY not in scope
    assert seen[0] is scope


def test_an_untimed_scope_reads_as_no_phases_rather_than_raising():
    for scope in ({}, {spans.KEY: "not a dict"}, {spans.KEY: {}}):
        assert spans.phases_of(scope) is None
    assert spans.dominant(None) == spans.dominant({}) == ""


def test_a_stamp_that_cannot_be_written_never_fails_the_request(clock):
    class Unwritable(dict):
        def __setitem__(self, key, value):
            raise RuntimeError("no")

    scope = _scope() | {spans.KEY: Unwritable(entry=0.0)}
    sent = _serve(spans.PhaseInner(_application(clock)), scope)
    assert [m["type"] for m in sent] == ["http.response.start"] + ["http.response.body"] * 2


def test_the_app_span_is_stamped_even_when_the_handler_raises(clock):
    """The layer measuring a request neither swallows its exception nor loses its span."""
    async def app(scope, receive, send):
        clock.advance(2.0)
        raise ValueError("boom")

    scope = _scope()
    with pytest.raises(ValueError, match="boom"):
        _serve(spans.PhaseOuter(spans.PhaseInner(app)), scope)
    assert spans.phases_of(scope)["app_ms"] == 2000.0


@pytest.mark.parametrize(("phases", "elapsed_ms", "named"), [
    ({"pre_ms": 0.2, "app_ms": 0.1, "send_ms": 0.0}, None, "pre"),
    ({"pre_ms": 0.2, "app_ms": 0.1, "send_ms": 0.0}, 11_630.0, ""),
    ({"pre_ms": 9_000.0}, 11_630.0, "pre"),
])
def test_a_span_too_small_to_explain_the_wait_names_nothing(phases, elapsed_ms, named):
    """Attribution is a claim: the largest of three rounding errors still explains nothing."""
    assert spans.dominant(phases, elapsed_ms) == named
