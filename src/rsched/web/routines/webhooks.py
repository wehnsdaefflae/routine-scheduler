"""Webhook ingest: the ONE unauthenticated API route, called by third parties, whose per-trigger URL
token is the auth.

It only RECORDS the event, in the trigger spool; firing is `daemon/managers/triggers.py`'s, which
keeps one run per routine and coalescing in one place. A leaked URL can neither learn whether
a routine exists (every refusal of a slug, a token or a switched-off routine is the same 404) nor
fill the disk (a size cap, a rate limit per slug, a cap on the spool), and no payload is echoed or
logged.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from collections import deque
from typing import NoReturn

from fastapi import APIRouter, HTTPException, Request

from rsched.runs import registry
from rsched.scheduling import triggers

log = logging.getLogger("rsched.hooks")

router = APIRouter(tags=["hooks"])

#: How many events one slug may have accepted per window; the spool cap backstops it.
RATE_WINDOW_S = 60.0
RATE_MAX_ACCEPTS = 30

#: Compared when a slug has no webhook, so that it answers no faster than a wrong token does.
_DUMMY_TOKEN = secrets.token_urlsafe(24)


def _reject(status: int, slug: str, client: str, reason: str, detail: str) -> NoReturn:
    log.warning("hook rejected routine=%s client=%s status=%d (%s)",
                slug, client, status, reason)
    raise HTTPException(status, detail)


def _match_webhook(info: registry.RoutineInfo | None, token: str) -> dict | None:
    """The slug's webhook trigger holding this token, or None, in constant time: every candidate is
    compared, and a slug with none costs one comparison too. Over bytes, because the token is
    whatever the caller put in the URL and `compare_digest` raises on a non-ASCII `str`.
    """
    candidates = ([t for t in info.cfg.triggers if t.get("type") == "webhook"]
                  if info is not None else [])
    presented = token.encode()
    matched: dict | None = None
    for t in candidates:
        if secrets.compare_digest(str(t.get("token") or "").encode(), presented):
            matched = t
    if not candidates:
        secrets.compare_digest(_DUMMY_TOKEN.encode(), presented)
    return matched


async def _read_capped(request: Request) -> bytes | None:
    """The body, or None once it runs past `MAX_PAYLOAD_BYTES`: read as a stream, so a missing or
    lying Content-Length cannot buffer an unbounded body first.
    """
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > triggers.MAX_PAYLOAD_BYTES:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def _rate_window(request: Request, slug: str) -> deque[float]:
    """The slug's accept times within the window. In memory, on `app.state`: one process serves
    every request, and the durable limit is the spool cap.
    """
    if not hasattr(request.app.state, "hook_accepts"):
        request.app.state.hook_accepts = {}
    window: deque[float] = request.app.state.hook_accepts.setdefault(slug, deque())
    now = time.monotonic()
    while window and now - window[0] > RATE_WINDOW_S:
        window.popleft()
    return window


@router.post("/webhooks/{slug}/{token}", status_code=202)
async def receive_hook(request: Request, slug: str, token: str) -> dict:
    """Record one event: any body, stored as text. The daemon acts on it at its next tick
    (docs/triggers.md).
    """
    server = request.app.state.server
    client = request.client.host if request.client else "?"
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > triggers.MAX_PAYLOAD_BYTES:
        _reject(413, slug, client, f"declared content-length {declared}", "payload too large")
    body = await _read_capped(request)
    if body is None:
        _reject(413, slug, client, "streamed body over cap", "payload too large")
    # The whole catalog on purpose: a lookup by slug would answer a known one at another speed than
    # an unknown one. In a thread, because nobody has authenticated yet and the walk would hold up
    # every other request on the loop.
    info = (await asyncio.to_thread(registry.scan, server)).get(slug)
    trigger = _match_webhook(info, token)
    # `fireable`, not `enabled`: an event of a retired routine would be accepted and dropped unread
    if info is None or trigger is None or not info.fireable:
        why = ("unknown routine" if info is None
               else "no matching token" if trigger is None else "routine switched off or retired")
        _reject(404, slug, client, why, "unknown hook")
    window = _rate_window(request, slug)
    if len(window) >= RATE_MAX_ACCEPTS:
        _reject(429, slug, client, "rate limit", "too many events — slow down")
    if len(triggers.pending_events(server.routines_home, slug)) >= triggers.MAX_PENDING_EVENTS:
        _reject(429, slug, client, "spool full", "too many pending events — slow down")
    window.append(time.monotonic())
    triggers.write_event(server.routines_home, slug,
                         trigger_id=str(trigger["id"]),
                         payload=body.decode("utf-8", "replace"),
                         content_type=request.headers.get("content-type", ""),
                         client=client)
    return {"ok": True}
