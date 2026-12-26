"""Web Push: the browser's key and subscriptions, each thing waiting on a person pushed once and
withdrawn once it is settled, and a push held back while that person is at the console.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from pathlib import Path

import pytest
import pywebpush

from helpers import tmp_server
from rsched.core.ids import now_iso
from rsched.core.paths import atomic_write_json
from rsched.daemon import push
from rsched.daemon.events import EventBus
from rsched.messages import pending, questions
from run_builders import hammer

SUB_A = {"endpoint": "https://push.example/a", "keys": {"p256dh": "x", "auth": "y"}}
SUB_B = {"endpoint": "https://push.example/b", "keys": {"p256dh": "x", "auth": "y"}}


@pytest.fixture
def server(tmp_path):
    """A server whose push state lands beside its config file."""
    return tmp_server(tmp_path, create=False, source=tmp_path / "config.yaml",
                      libraries_home=tmp_path / "library")


@pytest.fixture
def sent(monkeypatch):
    """Every payload the sender would have put on the wire."""
    payloads: list[dict] = []
    monkeypatch.setattr(push, "_send_one",
                        lambda _srv, _sub, payload: payloads.append(payload) or True)
    return payloads


def _answer(routine_dir: Path, qid: str) -> None:
    """Settle a decision: an answer file in the inbox is what marks it answered."""
    (routine_dir / "inbox" / f"answer-{qid}.json").write_text(json.dumps({"text": "yes"}),
                                                              encoding="utf-8")


# ---- the key and the subscriptions ---------------------------------------------------------


def test_vapid_key_generated_once_and_stable(tmp_path, server):
    key1 = push.vapid_public_key(server)
    key2 = push.vapid_public_key(server)
    assert key1 == key2 and len(key1) > 40 and "=" not in key1   # urlsafe, unpadded
    assert (tmp_path / "vapid-private.pem").exists()


def test_concurrent_first_use_yields_one_key(tmp_path, server):
    """Two requests that each generated a pair would leave one browser subscribed to a key whose
    private half is gone."""
    keys: list[str] = []
    assert hammer(lambda _tag: keys.append(push.vapid_public_key(server))) == []
    assert len(set(keys)) == 1 and keys[0] == push.vapid_public_key(server)
    assert (tmp_path / "vapid-private.pem").stat().st_mode & 0o777 == 0o600


def test_subscription_store_upserts_by_endpoint(server):
    assert push.subscriptions(server) == []
    assert push.add_subscription(server, SUB_A) == 1
    assert push.add_subscription(server, SUB_B) == 2
    assert push.add_subscription(server, {**SUB_A, "keys": {"p256dh": "new", "auth": "n"}}) == 2
    subs = push.subscriptions(server)
    assert {s["endpoint"] for s in subs} == {SUB_A["endpoint"], SUB_B["endpoint"]}
    assert push.remove_subscription(server, SUB_A["endpoint"]) == 1
    assert push.remove_subscription(server, "https://push.example/ghost") == 1


def test_dead_subscription_is_dropped(monkeypatch, server):
    push.vapid_public_key(server)                # ensure a key exists for the send path
    push.add_subscription(server, SUB_A)

    class _Resp:
        status_code = 410

    def gone(**kwargs):
        raise pywebpush.WebPushException("gone", response=_Resp())

    monkeypatch.setattr(pywebpush, "webpush", gone)
    assert push.send_to_all(server, {"title": "t"}) == 0
    assert push.subscriptions(server) == []      # 410 → removed on the spot


def test_send_asks_the_push_service_to_hold_the_message(monkeypatch, server):
    """The library's default discards a message its device cannot take at once, which loses exactly
    the push an away person needs while the send still looks successful."""
    push.vapid_public_key(server)
    push.add_subscription(server, SUB_A)
    seen: dict = {}
    monkeypatch.setattr(pywebpush, "webpush", lambda **kw: seen.update(kw))
    assert push.send_to_all(server, {"title": "t"}) == 1
    assert seen["ttl"] >= 3600, seen.get("ttl")


# ---- each decision once --------------------------------------------------------------------


def test_notify_pushes_each_new_decision_once(make_routine, server, sent):
    d = make_routine(slug="asker")
    questions.file_question(d, "q-1", "Ship it?", ["yes", "no"], "20260712-070000")
    push.add_subscription(server, SUB_A)

    assert push.notify_new_decisions(server) == 1
    assert sent[0]["tag"] == "rsched-q-1" and "Ship it?" in sent[0]["body"]
    assert sent[0]["url"] == "/#/questions" and "asker" in sent[0]["title"]
    # the same decision never pushes twice…
    assert push.notify_new_decisions(server) == 0
    # …but a new one does
    questions.file_question(d, "q-2", "And now?", [], "20260712-080000")
    assert push.notify_new_decisions(server) == 1
    assert sent[-1]["tag"] == "rsched-q-2"


def test_answered_decision_is_withdrawn(make_routine, server, sent):
    """A `close` push with the same tag clears the notification from the phone, once."""
    d = make_routine(slug="asker")
    questions.file_question(d, "q-1", "Ship it?", ["yes", "no"], "20260712-070000")
    push.add_subscription(server, SUB_A)

    assert push.notify_new_decisions(server) == 1        # the ask goes out
    assert not sent[-1].get("close")

    # the operator answers it — an inbox answer file is the durable answered marker
    _answer(d, "q-1")

    assert push.notify_new_decisions(server) == 1        # exactly one withdrawal push
    assert sent[-1]["close"] is True and sent[-1]["tag"] == "rsched-q-1"

    # idempotent: the qid was forgotten, so a further pass sends nothing
    before = len(sent)
    assert push.notify_new_decisions(server) == 0
    assert len(sent) == before


def test_a_standing_proposal_is_pushed_and_withdrawn_once_decided(server, sent):
    """A queued proposal waits on a person exactly as a question does. The record is written
    straight to the queue, whose own writer judges it against a library this server does not
    have."""
    rec = {"id": pending.new_id(), "kind": "create_routine", "routine": "scout",
           "run_id": "scout:20260712-070000", "created_at": now_iso(),
           "summary": "create routine new-one", "fields": {"slug": "new-one"}}
    pending.pending_dir(server.routines_home).mkdir(parents=True, exist_ok=True)
    atomic_write_json(pending.pending_dir(server.routines_home) / f"{rec['id']}.json", rec)
    push.add_subscription(server, SUB_A)

    assert push.notify_new_decisions(server) == 1
    assert sent[-1]["tag"] == f"rsched-{rec['id']}" and "scout" in sent[-1]["title"]
    assert "create routine new-one" in sent[-1]["body"]
    assert push.notify_new_decisions(server) == 0          # never twice
    assert pending.drop(server.routines_home, rec["id"])
    assert push.notify_new_decisions(server) == 1
    assert sent[-1] == {"tag": f"rsched-{rec['id']}", "close": True}


def test_notify_is_a_noop_without_subscribers(make_routine, server, sent):
    d = make_routine(slug="quiet")
    questions.file_question(d, "q-9", "Anyone?", [], "20260712-070000")
    assert push.notify_new_decisions(server) == 0
    assert sent == []
    # nothing was marked as pushed, so a browser subscribing later still gets the open one
    push.add_subscription(server, SUB_A)
    assert push.notify_new_decisions(server) == 1


async def test_a_busy_bus_cannot_hold_a_push_back(monkeypatch):
    """Every model call of every live run is a bus event, so a busy fleet never falls silent for
    the window that ends a burst: the longest wait is capped, and the pass runs while the chatter
    goes on."""
    monkeypatch.setattr(push, "_QUIET_S", 30)
    monkeypatch.setattr(push, "_MAX_COALESCE_S", 0.05)
    passes = []
    monkeypatch.setattr(push, "notify_new_decisions", lambda _server: passes.append(1) or 0)
    bus = EventBus()
    listener = asyncio.create_task(push.bus_listener(object(), bus))
    async with asyncio.timeout(20):
        while len(passes) < 2:
            bus.publish({"event": "llm_task"})
            await asyncio.sleep(0.005)
    listener.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await listener


# ---- presence -----------------------------------------------------------------------------


def test_nothing_is_pushed_to_a_person_at_the_console(make_routine, server, sent):
    d = make_routine(slug="asker")
    questions.file_question(d, "q-present", "Ship it?", ["yes", "no"], "20260712-070000")
    push.add_subscription(server, SUB_A)
    push.note_presence(server)

    assert push.notify_new_decisions(server) == 0
    assert sent == []


def test_one_push_once_the_presence_window_lapses(make_routine, server, sent):
    """The ask is held, not lost: the first pass after the window pushes it, exactly once."""
    d = make_routine(slug="asker")
    questions.file_question(d, "q-lapse", "Ship it?", ["yes", "no"], "20260712-070000")
    push.add_subscription(server, SUB_A)

    push.note_presence(server, now=time.time() - push.PRESENCE_S - 1)

    assert push.notify_new_decisions(server) == 1
    assert sent[0]["tag"] == "rsched-q-lapse"
    assert push.notify_new_decisions(server) == 0


def test_a_decision_settled_at_the_console_is_never_pushed(make_routine, server, sent):
    """The case the hold is for. No withdrawal either, because nothing reached the phone."""
    d = make_routine(slug="asker")
    questions.file_question(d, "q-settled", "Ship it?", ["yes", "no"], "20260712-070000")
    push.add_subscription(server, SUB_A)
    push.note_presence(server)
    assert push.notify_new_decisions(server) == 0

    _answer(d, "q-settled")
    push.note_presence(server, now=time.time() - push.PRESENCE_S - 1)

    assert push.notify_new_decisions(server) == 0
    assert sent == []


def test_a_withdrawal_is_never_held_by_presence(make_routine, server, sent):
    """It clears a notification already on the phone: held back, a stale alert would stay for an
    ask already answered."""
    d = make_routine(slug="asker")
    questions.file_question(d, "q-away", "Ship it?", ["yes", "no"], "20260712-070000")
    push.add_subscription(server, SUB_A)
    assert push.notify_new_decisions(server) == 1
    sent.clear()

    push.note_presence(server)
    _answer(d, "q-away")

    assert push.notify_new_decisions(server) == 1
    assert sent[0] == {"tag": "rsched-q-away", "close": True}


def test_an_unreadable_presence_reads_as_absence(server):
    """A push too many costs a glance, one too few leaves a decision unanswered. A stamp from the
    future, left by a clock that jumped, would otherwise silence every push until the clock
    caught up."""
    assert push.at_console(server) is False              # no file at all

    for shape in ({}, {"at": None}, {"at": "soon"}, {"at": time.time() + 10_000}):
        atomic_write_json(push.push_dir(server) / "push-presence.json", shape)
        assert push.at_console(server) is False, shape

    push.note_presence(server)
    assert push.at_console(server) is True


def test_the_push_routes_and_what_an_installed_console_needs(api_client):
    """The worker is served from the root so its scope is the whole console, and the manifest from
    the root with `standalone`, without which a phone's browser offers no Web Push."""
    c, _tmp = api_client
    info = c.get("/api/push").json()
    assert info["subscriptions"] == 0 and len(info["public_key"]) > 40
    r = c.post("/api/push/subscribe", json={"subscription": SUB_A})
    assert r.json() == {"ok": True, "subscriptions": 1}
    assert c.post("/api/push/subscribe", json={"subscription": {}}).status_code == 400
    r = c.post("/api/push/unsubscribe", json={"endpoint": SUB_A["endpoint"]})
    assert r.json() == {"ok": True, "subscriptions": 0}
    worker = c.get("/sw.js")
    assert worker.status_code == 200 and "javascript" in worker.headers["content-type"]
    assert "notificationclick" in worker.text
    manifest = c.get("/manifest.webmanifest")
    assert manifest.status_code == 200 and "manifest+json" in manifest.headers["content-type"]
    assert manifest.json()["display"] == "standalone"
    home = c.get("/").text
    assert "/manifest.webmanifest" in home and "apple-mobile-web-app-capable" in home
    assert c.get("/static/icon.svg").status_code == 200
