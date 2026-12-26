"""The Items page of the self-audit: what it serves, the feedback it writes into the routine's
inbox, and the open decisions it shares with the Decisions page.
"""

from __future__ import annotations

import pytest

from helpers import seed_report
from rsched.core.paths import append_jsonl, atomic_write_json, read_json

OPEN = {"id": "D2", "title": "Pick a path", "detail": "context", "status": "open",
        "options": ["A", "B"]}


@pytest.fixture
def audit(api_client, make_routine):
    """(client, the self-audit's dir)."""
    client, _ = api_client
    return client, make_routine(slug="self-audit")


def _report(d, *decisions, generated="2026-07-11T09:00:00+00:00", findings=()) -> None:
    seed_report(d, {"generated": generated, "findings": list(findings),
                    "decisions": list(decisions)})


def _items(client) -> dict:
    return client.get("/api/items").json()


def _cards(client, **having) -> list[dict]:
    """The self-audit's rows on the Decisions page."""
    return [q for q in client.get("/api/questions").json()["items"] if q.get("meta")
            and all(bool(q.get(k)) is v for k, v in having.items())]


def _consume(d) -> None:
    """What a run does with its queue."""
    for message in (d / "inbox").glob("msg-*.json"):
        message.unlink()


def test_an_instance_without_a_self_audit_has_an_empty_page(api_client):
    client, _ = api_client
    body = _items(client)
    assert (body["exists"], body["items"], body["total"], body["queued"]) == (False, [], 0, [])
    assert body["counts"]["active"]["worklist"] == 0
    assert (body["report"], body["last_run"], body["answered_decisions"]) == (None, None, [])


def test_the_page_lists_the_items_and_the_newest_change_first(audit):
    client, d = audit
    _report(d, OPEN, findings=[{"id": "F1", "severity": "problem", "title": "t", "detail": "d",
                                "evidence": ["x:1"]}])
    for day, summary in (("01", "old change"), ("08", "recent change")):
        append_jsonl(d / "audit" / "changelog.jsonl",
                     {"ts": f"2026-07-{day}T09:00:00+02:00", "commit": f"00000{day}",
                      "summary": summary})
    body = _items(client)
    assert body["exists"] is True
    assert {i["id"] for i in body["items"]} == {"F1", "D2"}
    assert [c["summary"] for c in body["changelog"]] == ["recent change", "old change"]


@pytest.mark.parametrize(("body", "text"), [
    ({"kind": "comment", "target": "F1", "text": "please fix"},
     "[AUDIT feedback · finding F1] please fix"),
    ({"kind": "decision", "target": "D1", "choice": "a", "text": "do it"},
     "[AUDIT decision · D1] selected: a — do it"),
    ({"kind": "general", "text": "focus on speed"}, "[AUDIT note] focus on speed"),
])
def test_feedback_is_queued_for_the_next_run_and_shown_as_waiting(audit, body, text):
    client, d = audit
    r = client.post("/api/audit/feedback", json=body).json()
    assert r["delivery"] == "next-run"
    assert read_json(d / "inbox" / f"{r['id']}.json")["text"] == text
    [queued] = _items(client)["queued"]
    assert (queued["id"], queued["text"], queued["kind"]) == (r["id"], text, body["kind"])
    assert queued["ts"]


def test_two_comments_in_one_second_are_two_messages(audit):
    client, d = audit
    for n in range(3):
        client.post("/api/audit/feedback", json={"kind": "general", "text": f"note {n}"})
    assert len(list((d / "inbox").glob("msg-*.json"))) == 3


@pytest.mark.parametrize("body", [{"kind": "comment", "target": "F1"},
                                  {"kind": "bogus", "text": "x"}])
def test_feedback_that_says_nothing_is_refused(audit, body):
    client, d = audit
    assert client.post("/api/audit/feedback", json=body).status_code == 400
    assert list((d / "inbox").glob("msg-*.json")) == []


def test_queued_feedback_is_edited_in_place_until_a_run_read_it(audit):
    client, d = audit
    comment = {"kind": "comment", "target": "F1", "text": "first take"}
    mid = client.post("/api/audit/feedback", json=comment).json()["id"]
    [first] = _items(client)["queued"]
    r = client.put(f"/api/audit/feedback/{mid}", json={**comment, "text": "second take"})
    assert (r.status_code, r.json()["id"]) == (200, mid)
    [edited] = _items(client)["queued"]
    assert (edited["raw"], edited["target"], edited["ts"]) == ("second take", "F1", first["ts"])
    assert edited["text"] == "[AUDIT feedback · finding F1] second take"
    assert read_json(d / "inbox" / f"{mid}.json")["edited"]
    assert client.put(f"/api/audit/feedback/{mid}",
                      json={**comment, "text": ""}).status_code == 400
    _consume(d)
    assert client.put(f"/api/audit/feedback/{mid}", json=comment).status_code == 404


def test_every_queued_message_is_withdrawn_through_the_routines_own_queue(audit):
    """A plain message is on the same queue, but it is no feedback: this channel would rewrite it
    into a shape it never had."""
    client, d = audit
    tagged = client.post("/api/audit/feedback", json={"kind": "general", "text": "x"}).json()["id"]
    atomic_write_json(d / "inbox" / "msg-injected.json", {"text": "hi", "ts": "t"})
    assert client.put("/api/audit/feedback/msg-injected",
                      json={"kind": "general", "text": "x"}).status_code == 404
    assert {q["id"]: q["kind"] for q in _items(client)["queued"]} == {
        tagged: "general", "msg-injected": ""}
    for mid in (tagged, "msg-injected"):
        assert client.delete(f"/api/routines/self-audit/messages/{mid}").status_code == 200
        assert not (d / "inbox" / f"{mid}.json").exists()
        assert client.delete(f"/api/routines/self-audit/messages/{mid}").status_code == 404
    assert client.delete(
        "/api/routines/self-audit/messages/msg-..%2Fescape").status_code == 404


def test_only_an_open_choice_is_a_card_on_the_decisions_page(audit):
    """What is settled or being built has nothing to choose, and one option is an acknowledgment;
    no options at all is a question in words."""
    client, d = audit
    _report(d, {"id": "D1", "title": "Old one", "detail": "SETTLED by user: done.", "options": []},
            {**OPEN, "options": ["A", "B", "leave as-is"]},
            {"id": "D3", "title": "Closed", "detail": "x", "status": "settled", "options": []},
            {"id": "D4", "title": "Under way", "detail": "x", "status": "in_progress",
             "options": ["phase 1 next run"]},
            {"id": "D5", "title": "Rubber stamp", "detail": "x", "status": "open",
             "options": ["ordered — build in increments"]},
            {"id": "D6", "title": "What should this be called?", "detail": "x", "status": "open",
             "options": []})
    cards = _cards(client)
    assert [q["qid"] for q in cards] == ["audit:D2", "audit:D6"]
    assert (cards[0]["routine"], cards[0]["options"]) == ("self-audit", ["A", "B", "leave as-is"])
    assert "Pick a path" in cards[0]["question"]

    r = client.post("/api/questions/audit:D2/answer", json={"text": "A"})
    assert r.status_code == 200 and r.json()["meta"] is True
    [message] = (d / "inbox").glob("msg-*.json")
    assert read_json(message)["text"] == "[AUDIT decision · D2] selected: A"
    assert [q["qid"] for q in _cards(client, answered=False)] == ["audit:D6"]
    for closed in ("D9", "D4"):
        assert client.post(f"/api/questions/audit:{closed}/answer",
                           json={"text": "x"}).status_code == 404


def test_an_answered_decision_stays_answered_on_both_pages_until_it_is_asked_again(audit):
    """The report lists it open until its next edition, and a run may consume the answer at once:
    judged by the queue alone it would come back, and be answered again and again."""
    client, d = audit
    _report(d, OPEN)
    assert [q["qid"] for q in _cards(client, answered=False)] == ["audit:D2"]
    assert _items(client)["answered_decisions"] == []
    assert client.post("/api/questions/audit:D2/answer", json={"text": "A"}).status_code == 200
    _consume(d)
    assert _cards(client, answered=False) == []
    page = _items(client)
    assert (page["queued"], page["answered_decisions"]) == ([], ["D2"])
    assert [i["status"] for i in page["items"] if i["id"] == "D2"] == ["open"]

    # the answer is stamped with the real clock, so the newer report lies far ahead of it
    _report(d, {**OPEN, "title": "Pick a path (round 2)"}, generated="2099-01-01T00:00:00+00:00")
    assert [q["qid"] for q in _cards(client, answered=False)] == ["audit:D2"]
    assert _items(client)["answered_decisions"] == []
