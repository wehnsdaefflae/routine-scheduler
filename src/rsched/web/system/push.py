"""Web Push as the browser drives it: the public key, its subscription, the presence heartbeat and
a test notification. The state and the sending are `daemon/push.py`'s.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from rsched.daemon import push

router = APIRouter(tags=["push"])


class SubscribeBody(BaseModel):
    """The browser's `PushSubscription`, as it serializes itself."""

    subscription: dict


class UnsubscribeBody(BaseModel):
    """The subscription to drop, by its endpoint URL."""

    endpoint: str


@router.get("/push")
def push_info(request: Request) -> dict:
    """The VAPID public key a browser subscribes with, and how many browsers have."""
    server = request.app.state.server
    try:
        key = push.vapid_public_key(server)
    except Exception as exc:
        raise HTTPException(503, f"push keys unavailable: {exc}") from exc
    return {"public_key": key, "subscriptions": len(push.subscriptions(server))}


@router.post("/push/subscribe")
def subscribe(request: Request, body: SubscribeBody) -> dict:
    if not body.subscription.get("endpoint"):
        raise HTTPException(400, "subscription needs an endpoint")
    n = push.add_subscription(request.app.state.server, body.subscription)
    return {"ok": True, "subscriptions": n}


@router.post("/push/unsubscribe")
def unsubscribe(request: Request, body: UnsubscribeBody) -> dict:
    n = push.remove_subscription(request.app.state.server, body.endpoint)
    return {"ok": True, "subscriptions": n}


@router.post("/push/present")
def present(request: Request) -> dict:
    """Record that a console tab is open and in the foreground: the decision sender holds a push
    back for `push.PRESENCE_S` after the last such beat.

    Its own POST rather than a side effect of the `/api/status` poll: scripts and runs read
    status too, and only the client knows whether a person is looking.
    """
    at = push.note_presence(request.app.state.server)
    return {"ok": True, "at": at, "window_s": push.PRESENCE_S}


@router.post("/push/test")
def send_test(request: Request) -> dict:
    """One test notification to every subscribed browser — the Settings page's proof."""
    sent = push.send_to_all(request.app.state.server, {
        "title": "rsched · test notification",
        "body": "Web Push works — decisions will reach this browser.",
        "tag": "rsched-test", "url": "/#/questions"})
    return {"ok": True, "sent": sent}
