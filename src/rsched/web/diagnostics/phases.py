"""Where one request's elapsed time went: before the application, in it, or after it.

- `pre_ms`: from the outer layer to the inner one, the middlewares between them and any wait
  for the event loop on the way;
- `app_ms`: routing, dependencies, the handler and building the response;
- `send_ms`: from the application returning to the last response byte.

Two pure-ASGI layers stamp the scope, because a layer cannot time how long it took to reach
itself, and only a raw `send` wrapper sees the response events. A stamp never fails a request.

`pre` and `app` also go out on every response as `Server-Timing`, set at the first byte — the
last moment a header can be. The browser has its own measurement of the same request (Resource
Timing, which the console reads for a slow row); with the server's figure beside it, how much of
a wait was the connection queue is arithmetic instead of a hypothesis.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

log = logging.getLogger("rsched.web")

#: The scope key the layers share. A scope the outer layer never touched has no entry.
KEY = "rsched_phases"

#: How much of the measured wait the named span must hold. Below it the word is withheld: a span
#: that explains almost none of the wait would name a wrong cause as confidently as a right one.
ATTRIBUTION_FLOOR = 0.5


def mark(scope: Scope, name: str) -> None:
    """Stamp `name` on this scope, if it is carrying a phase record. Never raises."""
    try:
        stamps = scope.get(KEY)
        if stamps is not None:
            stamps[name] = time.monotonic()
    except Exception:   # deliberately broad: a timing stamp may never fail a request
        log.debug("phase stamp %s failed", name, exc_info=True)


def phases_of(scope: Mapping) -> dict[str, float] | None:
    """The spans known so far, in milliseconds, or None for an untimed scope.

    Read while the response is still going out, as the slow-request middleware does, there is no
    `app_out` yet: `app_ms` then runs to the first byte and `send_ms` is absent.
    """
    stamps = (scope or {}).get(KEY)
    if not isinstance(stamps, dict) or "entry" not in stamps:
        return None

    def span(start: str, *ends: str) -> float | None:
        end = next((stamps[name] for name in ends if stamps.get(name) is not None), None)
        return None if end is None or stamps.get(start) is None \
            else round((end - stamps[start]) * 1000, 1)

    spans = {"pre_ms": span("entry", "app_in"),
             "app_ms": span("app_in", "app_out", "first_byte"),
             "send_ms": span("app_out", "last_byte", "first_byte"),
             "first_byte_ms": span("entry", "first_byte"),
             "total_ms": span("entry", "last_byte", "first_byte")}
    return {name: value for name, value in spans.items() if value is not None} or None


def server_timing(phases: Mapping[str, float] | None) -> str:
    """The spans as a `Server-Timing` header value — "" when nothing is known yet.

    The browser's own Resource Timing says how long the whole request took and how much of that
    was waiting for a connection; this says how much of the rest the SERVER holds, measured by
    the layers themselves. With both, a slow row is arithmetic rather than a hypothesis: the
    queue wait, the server's figure, and whatever the two do not account for.
    """
    known = [(name, phases[f"{name}_ms"]) for name in ("pre", "app")
             if phases and f"{name}_ms" in phases]
    return ", ".join(f"{name};dur={value}" for name, value in known)


def dominant(phases: Mapping[str, float] | None, elapsed_ms: float | None = None) -> str:
    """Which span holds most of the wait: `pre`, `app`, `send`, or "" when it is not known.

    `elapsed_ms` is the wait as the caller measured it. The layers do not bracket the whole
    request, so the largest span can still be a rounding error beside it (`ATTRIBUTION_FLOOR`).
    """
    known = {name: phases[f"{name}_ms"] for name in ("pre", "app", "send")
             if f"{name}_ms" in phases} if phases else {}
    if not known:
        return ""
    best = max(known, key=lambda name: known[name])
    if elapsed_ms and known[best] < ATTRIBUTION_FLOOR * elapsed_ms:
        return ""
    return best


class PhaseOuter:
    """Stamps arrival, then the first and last response byte. `web/middleware` adds it outside every
    layer but its two function middlewares, which no span covers. Websockets pass through untimed.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        scope[KEY] = {"entry": time.monotonic()}

        async def stamping_send(message: Message) -> None:
            kind = message.get("type")
            if kind == "http.response.start":
                mark(scope, "first_byte")
                # The last moment a header can be set, and the first at which `pre` and `app`
                # are both known: `app_out` has not happened, so `app_ms` runs to here.
                if value := server_timing(phases_of(scope)):
                    MutableHeaders(scope=message)["server-timing"] = value
            elif kind == "http.response.body" and not message.get("more_body"):
                mark(scope, "last_byte")
            await send(message)

        await self.app(scope, receive, stamping_send)


class PhaseInner:
    """Stamps where the middleware chain bottoms out and where it returns, raising or not. Added
    first, so every other middleware sits outside it.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        mark(scope, "app_in")
        try:
            await self.app(scope, receive, send)
        finally:
            mark(scope, "app_out")
