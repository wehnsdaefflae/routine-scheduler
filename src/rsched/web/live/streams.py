"""Live streams over WebSockets: a run's tail and the global event bus.

The generators yield `{"event", "data"}` items and know nothing of the transport; `serve` admits a
socket and `pump` feeds it, one JSON text frame per item. They are WebSockets because a browser
keeps only about six HTTP/1.1 connections per origin and an EventSource holds one for its whole
life. A WebSocket cannot send an Authorization header, so a socket is admitted by a ticket in its
query string: minted over the authed channel, short-lived, good for one socket and nothing else.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections.abc import AsyncGenerator, Callable
from pathlib import Path

from fastapi import WebSocket

from rsched.config import ServerConfig
from rsched.core.paths import read_json
from rsched.daemon.events import EventBus
from rsched.readmodels.decisions import prospects
from rsched.runs.registry import TERMINAL_STATES
from rsched.runs.transcript import read_events
from rsched.web.diagnostics.trace_store import record_server_trace

from .ioload import BusyError

POLL_S = 0.4
#: Silence after which a `ping` frame goes out; the client takes several missed ones for a dead
#: socket.
KEEPALIVE_S = 15.0
STREAM_TICKET_TTL_S = 60

#: Polls made after the run turned terminal, to drain the end of its transcript.
TERMINAL_POLLS = 3

#: Close codes. 1008 is the protocol's own "policy violation"; the 44xx ones mirror the HTTP
#: status they stand for. The client takes CLOSE_BUSY like any drop: it backs off and reconnects.
CLOSE_UNAUTHORIZED = 1008
CLOSE_GONE = 4404
CLOSE_BUSY = 4429

#: What a `state` event carries of the run's status.json.
STATE_FIELDS = ("state", "phase", "question", "turn", "usage", "model", "updated", "deliberation")

Stream = AsyncGenerator[dict, None]


def _event(name: str, data: dict) -> dict:
    return {"event": name, "data": data}


async def run_stream(run_dir: Path, start_offset: int = 0) -> Stream:
    """The run's transcript events from `start_offset` on, with a `state` event at every change of
    its state, phase or pending question, and one `end` once it is terminal and drained.
    """
    transcript = run_dir / "transcript.jsonl"
    offset = start_offset
    last_seen = None
    polls_left = TERMINAL_POLLS
    while True:
        # off the loop: on a slow filesystem each poll would otherwise stall every other request
        events, offset = await asyncio.to_thread(read_events, transcript, offset)
        for ev in events:
            yield _event("transcript", ev)
        raw = await asyncio.to_thread(read_json, run_dir / "status.json")
        status: dict = raw if isinstance(raw, dict) else {}
        state = status.get("state")
        question = status.get("question")
        # the question counts as a change of its own: the run page draws its form only on a
        # `state` event, and one question can follow another with state and phase unmoved
        qid = question.get("qid") if isinstance(question, dict) else None
        seen = (state, status.get("phase"), qid)
        if state and seen != last_seen:
            last_seen = seen
            yield _event("state", {name: status.get(name) for name in STATE_FIELDS})
        if state in TERMINAL_STATES:
            polls_left -= 1
            if polls_left <= 0:
                yield _event("end", {"state": state})
                return
        await asyncio.sleep(POLL_S)


async def traced_run_stream(run_dir: Path, start_offset: int, server: ServerConfig) -> Stream:
    """`run_stream` as the console reads it: a pending question says whether the change it proposes
    can be applied (`prospects.fitness`, as in the run's detail read), and the end leaves one
    `stream-close` row in the UI trace with why it closed: `end`, `cancelled` or `closed` when the
    transport went away under it, `error` when it failed. The client traces only how a drop looked
    from the browser; this row tells whose fault it was.
    """
    started = time.monotonic()
    carried = 0
    cause = "end"
    try:
        async for ev in run_stream(run_dir, start_offset):
            if ev["event"] == "transcript":
                carried += 1
            elif ev["event"] == "state" and ev["data"]["question"]:
                ev["data"]["question"] = await asyncio.to_thread(
                    prospects.fitness, server, ev["data"]["question"])
            yield ev
    except asyncio.CancelledError:
        cause = "cancelled"
        raise
    except GeneratorExit:
        cause = "closed"
        raise
    except Exception:
        cause = "error"
        raise
    finally:
        run_id = f"{run_dir.parent.parent.name}:{run_dir.name}"
        record_server_trace(server, kind="stream-close", target=run_id,
                            detail=f"{cause} after {round(time.monotonic() - started)}s, "
                                   f"{carried} events")


async def bus_stream(bus: EventBus) -> Stream:
    """The global event bus: badges, toasts and every view's live refresh."""
    with bus.subscribe() as q:
        while True:
            yield _event("bus", await q.get())


def admits(ws: WebSocket) -> bool:
    """Spend the socket's ticket: True when this process minted it and it is neither expired nor
    used. With auth disabled everyone is admitted, as `require_auth` does.
    """
    if not ws.app.state.server.token:
        return True
    ticket = ws.query_params.get("ticket") or ""
    expiry = ws.app.state.stream_tickets.pop(ticket, None) if ticket else None
    return expiry is not None and expiry >= time.monotonic()


async def serve(ws: WebSocket, open_stream: Callable[[], Stream]) -> None:
    """Admit the socket, then feed it the stream `open_stream()` returns, holding one of the
    server's live-stream slots until it closes.

    The socket is accepted before it can be refused, because a browser reports every rejected
    handshake as the same bare 1006. The ticket is judged first, so a caller without one learns
    neither the ceiling nor whether the run it named exists. `open_stream` raises LookupError for
    a resource that is not there.
    """
    await ws.accept()
    if not admits(ws):
        await ws.close(code=CLOSE_UNAUTHORIZED, reason="missing or invalid stream ticket")
        return
    try:
        with ws.app.state.stream_gate.hold():
            await _open_and_pump(ws, open_stream)
    except BusyError as exc:
        await ws.close(code=CLOSE_BUSY, reason=str(exc)[:120])


async def _open_and_pump(ws: WebSocket, open_stream: Callable[[], Stream]) -> None:
    try:
        stream = open_stream()
    except LookupError as exc:
        await ws.close(code=CLOSE_GONE, reason=str(exc)[:120])
        return
    await pump(ws, stream)


async def pump(ws: WebSocket, stream: Stream) -> None:
    """Send each item as one frame until the stream ends or the peer goes away.

    Three tasks share the socket: `forward` drains the stream, `keepalive` pings after a silence,
    and `peer` waits for the disconnect, the console sending nothing itself. The first to finish
    ends the others. A stream that ended closes the socket 1000 and one that failed 1011; a peer
    that left needs no close.
    """
    lock = asyncio.Lock()
    last_sent = time.monotonic()

    async def send(frame: dict) -> None:
        nonlocal last_sent
        async with lock:
            await ws.send_text(json.dumps(frame, ensure_ascii=False))
            last_sent = time.monotonic()

    async def forward() -> None:
        # Closed explicitly: a failed send leaves the generator suspended at its yield, and its
        # cleanup (the bus subscription, the close trace) must not wait for garbage collection.
        try:
            async for item in stream:
                await send(item)
        finally:
            await stream.aclose()

    async def keepalive() -> None:
        while True:
            await asyncio.sleep(max(0.0, last_sent + KEEPALIVE_S - time.monotonic()))
            if time.monotonic() - last_sent >= KEEPALIVE_S:
                await send({"event": "ping"})

    async def peer() -> None:
        while (await ws.receive())["type"] != "websocket.disconnect":
            pass

    forwarding = asyncio.create_task(forward())
    others = [asyncio.create_task(keepalive()), asyncio.create_task(peer())]
    try:
        await asyncio.wait([forwarding, *others], return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in (forwarding, *others):
            task.cancel()
        await asyncio.gather(forwarding, *others, return_exceptions=True)
    if forwarding.cancelled():
        return                              # the peer left, or the server is shutting down
    code = 1000 if forwarding.exception() is None else 1011
    with contextlib.suppress(Exception):    # the peer may have gone in the same instant
        await ws.close(code=code)
