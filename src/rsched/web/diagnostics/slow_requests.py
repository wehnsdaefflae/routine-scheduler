"""The timing middleware: every http request is counted while in flight, and one slower than
`app.state.slow_request_s` is recorded three ways: in a ring in memory (`/api/debug/slow`), as a
WARNING, and as a `slow` row in the trace store, the only one that outlives the process.

Live streams reach none of it: they are WebSockets, which an http middleware never sees, so
`in_flight 0` rules out contention with other http requests and nothing else.
"""

from __future__ import annotations

import collections
import logging
import time

from fastapi import FastAPI, Request

from rsched.core.ids import now_iso

from . import phases, stall_watch
from .trace_store import record_server_trace

log = logging.getLogger("rsched.web")

#: How many slow requests the in-memory ring holds.
SLOW_KEEP = 50


def install(app: FastAPI) -> None:
    """Wire the timing middleware and the stall watch onto `app`. Called after every other
    middleware, which makes this one the outermost: the time it measures includes them all.
    """
    app.state.in_flight = 0
    app.state.slow_request_s = stall_watch.SLOW_REQUEST_S
    app.state.slow_requests = collections.deque(maxlen=SLOW_KEEP)
    app.state.slow_watch = stall_watch.SlowWatch(app)

    @app.middleware("http")
    async def slow_requests(request: Request, call_next):
        app.state.in_flight += 1
        token = stall_watch.arm(app.state, request.method, str(request.url.path))
        started = time.monotonic()
        try:
            return await call_next(request)
        finally:
            app.state.in_flight -= 1
            took = time.monotonic() - started
            sample = stall_watch.disarm(app.state, token)
            if took >= app.state.slow_request_s:
                _slow(request, took, sample)


def _slow(request: Request, took: float, sample: str) -> None:
    """Record and log one request that was over the threshold."""
    state = request.app.state
    # `call_next` returned at the response's start, so the send span is not known yet.
    spans = phases.phases_of(request.scope) or {}
    entry = {"method": request.method, "path": str(request.url.path),
             "ts": now_iso(), "seconds": round(took, 2),
             "in_flight": state.in_flight, "sample": sample,
             **spans, "dominant": phases.dominant(spans, took * 1000)}
    record_slow_request(state, entry)
    log.warning("slow request: %s %s took %.1fs (in_flight=%d, pre=%sms app=%sms "
                "send=%sms, mostly %s)",
                request.method, request.url.path, took, state.in_flight,
                spans.get("pre_ms", "?"), spans.get("app_ms", "?"),
                spans.get("send_ms", "?"), entry["dominant"] or "unattributed")


def record_slow_request(state, entry: dict) -> None:
    """Keep one slow request in the ring and as a `slow` row under view `server`, beside the
    browser's own row for the same endpoint: the difference is the network and its queue.

    `detail` is parsed by readers outside this repo: `<n>ms` stays first and `in_flight <n>`
    keeps its shape, so a clause is only ever added after them, with `sample` last.
    """
    state.slow_requests.appendleft(entry)
    ms = round(float(entry.get("seconds") or 0) * 1000)
    clauses = [f"{ms}ms", str(entry.get("method") or "?"), f"in_flight {entry.get('in_flight')}"]
    dominant = str(entry.get("dominant") or "")
    # The spans are written even when no word is: without them an unattributed request would
    # read like one nothing measured.
    spans = " ".join(f"{name} {entry[key]}ms" for name, key in
                     (("pre", "pre_ms"), ("app", "app_ms"), ("send", "send_ms"),
                      ("first_byte", "first_byte_ms"))
                     if entry.get(key) is not None)
    if dominant or spans:
        clauses.append((f"mostly {dominant}" if dominant else "unattributed")
                       + (f" ({spans})" if spans else ""))
    if sample := str(entry.get("sample") or ""):
        clauses.append(f"sample {sample}")
    record_server_trace(state.server, kind="slow", target=str(entry.get("path") or ""),
                        detail=", ".join(clauses))
