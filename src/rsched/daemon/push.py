"""Web Push: tells a browser that is not looking at the console what waits on its person.

Nothing is sent until a browser subscribes (Settings → Notifications). The state lies beside
config.yaml: the VAPID key, the subscriptions, the console's last presence beat, and the asks
already pushed — which decide both what is new and what to withdraw. Best-effort: a failed push is
logged and never disturbs the daemon.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from pathlib import Path

from rsched.config import ServerConfig
from rsched.core.paths import atomic_write, atomic_write_json, config_file, file_lock, read_json
from rsched.readmodels.decisions import catalog

from .events import EventBus

log = logging.getLogger("rsched.push")

_VAPID_FILE = "vapid-private.pem"
_VAPID_SUB = "mailto:ops@routine-scheduler.local"
_SUBS_FILE = "push-subscriptions.json"
_NOTIFIED_FILE = "push-notified.json"
_NOTIFIED_CAP = 500
_PRESENT_FILE = "push-presence.json"

#: How long the push service holds a message for a device that is asleep. Its default is to discard
#: one it cannot deliver at once, which loses exactly the push an away person needs.
_TTL_SECONDS = 24 * 60 * 60

#: How long after a presence beat its person counts as at the console. The console beats every 30 s,
#: so a tab switch does not read as absence, and walking away does within minutes.
PRESENCE_S = 90.0

#: Bus silence that ends a burst of events, and the longest a pass waits while they keep coming: a
#: busy fleet, publishing every model call, never falls silent.
_QUIET_S = 2.0
_MAX_COALESCE_S = 10.0

_lock = threading.Lock()   # the subscriptions and notified files are read-modify-write


def push_dir(server: ServerConfig) -> Path:
    """Where push state lives: beside config.yaml, which a container mounts and so keeps."""
    return (server.source or config_file()).parent


# ---- VAPID keys --------------------------------------------------------------------------------


def vapid_public_key(server: ServerConfig) -> str:
    """The applicationServerKey a browser subscribes with (urlsafe base64, unpadded); the private
    key is generated on first use.

    Under a file lock and written atomically, readable by its owner only: two first requests that
    each generated a pair would leave one browser subscribed to a key whose private half is gone.
    """
    # deferred: heavy, and needed only once a browser asks
    from cryptography.hazmat.primitives import serialization
    from py_vapid import Vapid, b64urlencode

    path = push_dir(server) / _VAPID_FILE
    with file_lock(path.with_name(f".{path.name}.lock")):
        if path.exists():
            v = Vapid.from_file(str(path))
        else:
            v = Vapid()
            v.generate_keys()
            atomic_write(path, v.private_pem())
            log.info("push: generated VAPID keypair at %s", path)
    raw = v.public_key.public_bytes(serialization.Encoding.X962,
                                    serialization.PublicFormat.UncompressedPoint)
    return b64urlencode(raw)


# ---- the subscription store --------------------------------------------------------------------


def _subs_path(server: ServerConfig) -> Path:
    return push_dir(server) / _SUBS_FILE


def subscriptions(server: ServerConfig) -> list[dict]:
    """Every subscribed browser, as the browser described itself."""
    subs = read_json(_subs_path(server))
    return subs if isinstance(subs, list) else []


def add_subscription(server: ServerConfig, subscription: dict) -> int:
    """Add a browser, replacing its earlier entry (same endpoint). Returns how many there are."""
    with _lock:
        subs = [s for s in subscriptions(server)
                if s.get("endpoint") != subscription.get("endpoint")]
        subs.append(subscription)
        atomic_write_json(_subs_path(server), subs)
        return len(subs)


def remove_subscription(server: ServerConfig, endpoint: str) -> int:
    """Drop a browser; unknown ones are ignored. Returns how many remain."""
    with _lock:
        subs = [s for s in subscriptions(server) if s.get("endpoint") != endpoint]
        atomic_write_json(_subs_path(server), subs)
        return len(subs)


# ---- sending -----------------------------------------------------------------------------------


def _send_one(server: ServerConfig, subscription: dict, payload: dict) -> bool:
    """Push one payload to one browser; whether it was accepted. A subscription the push service
    calls gone is removed; any other failure is only logged.
    """
    # deferred: heavy, and most passes send nothing
    from pywebpush import WebPushException, webpush

    try:
        webpush(subscription_info=subscription,
                data=json.dumps(payload, ensure_ascii=False),
                vapid_private_key=str(push_dir(server) / _VAPID_FILE),
                vapid_claims={"sub": _VAPID_SUB},
                ttl=_TTL_SECONDS)
        return True
    except WebPushException as exc:
        code = getattr(getattr(exc, "response", None), "status_code", None)
        if code in (404, 410):
            remove_subscription(server, subscription.get("endpoint", ""))
            log.info("push: dropped dead subscription (%s)", code)
        else:
            log.warning("push: send failed: %s", exc)
        return False
    except Exception as exc:
        log.warning("push: send failed: %s", exc)
        return False


def send_to_all(server: ServerConfig, payload: dict) -> int:
    """Push one payload to every browser; how many accepted it."""
    return sum(_send_one(server, s, payload) for s in subscriptions(server))


# ---- presence ----------------------------------------------------------------------------------


def note_presence(server: ServerConfig, *, now: float | None = None) -> float:
    """Record that a console tab is open in the foreground; returns the stamp. Wall-clock, because
    the file outlives the process and an old stamp must then read as absence.
    """
    stamp = float(now if now is not None else time.time())
    atomic_write_json(push_dir(server) / _PRESENT_FILE, {"at": stamp})
    return stamp


def at_console(server: ServerConfig, *, now: float | None = None) -> bool:
    """Whether a beat arrived within `PRESENCE_S`.

    False for a missing, malformed or future stamp: a push too many costs a glance, one too few
    leaves a decision unanswered.
    """
    rec = read_json(push_dir(server) / _PRESENT_FILE)
    at = rec.get("at") if isinstance(rec, dict) else None
    if not isinstance(at, (int, float)):
        return False
    elapsed = float(now if now is not None else time.time()) - float(at)
    return 0 <= elapsed <= PRESENCE_S


# ---- what waits on a person --------------------------------------------------------------------


def _open_asks(server: ServerConfig) -> list[tuple[str, str, str]]:
    """What waits on a person, as (key, title, text): each open unanswered question by its qid and
    each standing proposal by its id. The lists the Decisions page reads, so the two never disagree.
    """
    asks = [(str(q["qid"]), f"decision needed · {q.get('routine', '?')}",
             str(q.get("question") or ""))
            for q in catalog.open_decisions(server) if q.get("qid") and not q.get("answered")]
    asks += [(str(p["id"]), f"proposal · {p.get('routine') or '?'}", str(p.get("summary") or ""))
             for p in catalog.open_proposals(server)]
    return asks


def notify_new_decisions(server: ServerConfig) -> int:
    """Push each ask not pushed before and withdraw each pushed one no longer open; how many sends
    were accepted. Does nothing while no browser is subscribed.

    While its person is at the console a new ask is held, not dropped: it stays out of the notified
    set, so the first pass after they leave pushes it once. A withdrawal is never held — it clears a
    notification already on their phone.
    """
    if not subscriptions(server):
        return 0
    asks = _open_asks(server)
    open_keys = {key for key, _, _ in asks}
    present = at_console(server)
    with _lock:
        notified = read_json(push_dir(server) / _NOTIFIED_FILE)
        notified = notified if isinstance(notified, list) else []
        known = set(notified)
        fresh = [] if present else [ask for ask in asks if ask[0] not in known]
        stale = [key for key in notified if key not in open_keys]
        if not fresh and not stale:
            return 0
        stale_set = set(stale)
        notified = ([key for key in notified if key not in stale_set]
                    + [key for key, _, _ in fresh])[-_NOTIFIED_CAP:]
        atomic_write_json(push_dir(server) / _NOTIFIED_FILE, notified)
    sent = 0
    for key, title, text in fresh:
        sent += send_to_all(server, {
            "title": title,
            "body": text.replace("\n", " ")[:160],
            "tag": f"rsched-{key}",
            "url": "/#/questions",
        })
    for key in stale:
        # `close` tells the service worker to clear the notification with this tag (sw.js)
        sent += send_to_all(server, {"tag": f"rsched-{key}", "close": True})
    return sent


async def bus_listener(server: ServerConfig, bus: EventBus) -> None:
    """One `notify_new_decisions` pass per burst of bus events, for the daemon's lifetime: any event
    may mean that something new waits on a person.
    """
    loop = asyncio.get_running_loop()
    with bus.subscribe() as q:
        while True:
            await q.get()
            deadline = loop.time() + _MAX_COALESCE_S
            while (left := deadline - loop.time()) > 0:
                try:
                    await asyncio.wait_for(q.get(), timeout=min(_QUIET_S, left))
                except TimeoutError:
                    break
            try:
                await asyncio.to_thread(notify_new_decisions, server)
            except Exception as exc:
                log.warning("push: notify pass failed: %s", exc)
