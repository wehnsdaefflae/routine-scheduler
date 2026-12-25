"""The global live stream: the ticket that opens a socket, the event-bus socket itself, and the
LLM-task snapshot the console reconciles against after a reconnect (the bus drops events for a
slow subscriber, so the live view alone can miss some).

The socket has a router of its own: an HTTP dependency fails on a websocket scope, which has no
Request, so it is admitted by its stream ticket inside `streams.serve` instead of by the bearer.
"""

from __future__ import annotations

import secrets
import time

from fastapi import APIRouter, Request, WebSocket

from rsched.web.live import streams

router = APIRouter()
ws_router = APIRouter()


@router.post("/stream-ticket")
def stream_ticket(request: Request) -> dict:
    """Mint a short-lived, unguessable query-string credential for ONE live-stream socket (the
    WebSocket API cannot send an Authorization header). `streams.admits` spends it on the
    handshake, so every reconnect mints its own; expired unspent tickets are purged here.
    """
    now = time.monotonic()
    tickets = request.app.state.stream_tickets
    # Mints run on worker threads and purge concurrently when every tab reconnects at once:
    # iterate a snapshot, and tolerate a ticket another mint already dropped.
    for stale, exp in list(tickets.items()):
        if exp < now:
            tickets.pop(stale, None)
    ticket = secrets.token_urlsafe(24)
    tickets[ticket] = now + streams.STREAM_TICKET_TTL_S
    return {"ticket": ticket, "ttl": streams.STREAM_TICKET_TTL_S}


@ws_router.websocket("/events")
async def global_events(ws: WebSocket) -> None:
    bus = ws.app.state.bus
    await streams.serve(ws, lambda: streams.bus_stream(bus))


@router.get("/llm-tasks", tags=["llm-tasks"])
async def llm_tasks(request: Request) -> dict:
    """The open processes and the live and just-finished LLM calls."""
    # async, because it only reads memory: a sync handler would queue for a pool thread behind
    # every slow request
    return request.app.state.llm_tasks.snapshot()
