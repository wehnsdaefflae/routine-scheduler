"""A message queued for a conversation can be seen, revised and withdrawn until a reply reads it."""

from __future__ import annotations

import json

import pytest

from decision_builders import bare_conversation, conversation_server
from servers import authed_client


@pytest.fixture
def convo(tmp_path):
    """(client, dir) of a conversation called `convo`, no run live."""
    server = conversation_server(tmp_path)
    d = bare_conversation(server.conversations_home, "convo", kind="conversation")
    with authed_client(server) as client:
        yield client, d


def _queue(conv_dir, text: str, *, via: str = "conversation") -> str:
    from rsched.messages import inbox

    return inbox.file_message(conv_dir, text, via=via).stem


def test_the_queued_messages_of_a_conversation_can_be_listed(convo):
    c, d = convo
    mid = _queue(d, "check the seat map again")

    r = c.get("/api/conversations/convo/messages")
    assert r.status_code == 200, r.text
    queued = r.json()["queued"]
    assert [m["text"] for m in queued] == ["check the seat map again"]
    assert queued[0]["id"] == mid     # what a revision or a withdrawal addresses


def test_a_consumed_message_is_not_listed_as_queued(convo):
    """Gone from the inbox is consumed: from then on the transcript owns it."""
    c, d = convo
    mid = _queue(d, "already read")
    (d / "inbox" / f"{mid}.json").unlink()

    assert c.get("/api/conversations/convo/messages").json()["queued"] == []


def test_revising_keeps_the_same_file_so_the_queue_position_holds(convo):
    c, d = convo
    first = _queue(d, "one")
    mid = _queue(d, "teh seat map")
    _queue(d, "three")

    r = c.put(f"/api/conversations/convo/messages/{mid}", json={"text": "the seat map"})
    assert r.status_code == 200, r.text

    path = d / "inbox" / f"{mid}.json"
    rec = json.loads(path.read_text(encoding="utf-8"))
    assert rec["text"] == "the seat map"
    assert rec["edited"], "an edit is stamped, so the run can tell it was revised"
    assert len(list((d / "inbox").glob("msg-*.json"))) == 3, "no second file"
    assert (d / "inbox" / f"{first}.json").exists(), "siblings untouched"


def test_revising_a_consumed_message_is_refused_and_says_why(convo):
    c, d = convo
    mid = _queue(d, "gone")
    (d / "inbox" / f"{mid}.json").unlink()

    r = c.put(f"/api/conversations/convo/messages/{mid}", json={"text": "too late"})
    assert r.status_code == 404
    assert "no longer queued" in r.json()["detail"]


def test_withdrawing_removes_the_delivery(convo):
    c, d = convo
    mid = _queue(d, "never mind")

    assert c.delete(f"/api/conversations/convo/messages/{mid}").status_code == 200
    assert not (d / "inbox" / f"{mid}.json").exists()
    assert c.get("/api/conversations/convo/messages").json()["queued"] == []


# ---- the id the echo bubble needs ------------------------------------------------------
