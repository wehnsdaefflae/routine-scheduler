"""The per-routine MESSAGES write surface (D74, docs/messages.md): inbox create/edit/delete
plus outbox retraction — the four-folder GET itself is covered in test_api.py."""

from __future__ import annotations

import json

import pytest

from rsched.core.paths import read_json
from rsched.messages import inbox as inbox_mod
from rsched.messages.reports import ledger
from servers import authed_client, make_test_server


@pytest.fixture
def client(tmp_path, make_routine):
    make_routine(slug="apir")
    make_routine(slug="peer")
    with authed_client(make_test_server(tmp_path)) as c:
        yield c, tmp_path


def test_inbox_message_create_edit_delete(client):
    """The inbox is the user's queue: create lands a msg-* file the next run drains, edit
    rewrites the SAME file (queue position holds, ts kept, edited stamped), delete
    withdraws it. Empty text is rejected on both writes."""
    c, tmp = client
    inbox = tmp / "routines" / "apir" / "inbox"

    r = c.post("/api/routines/apir/messages", data={"text": "check the portals\r\n"})
    assert r.status_code == 200
    mid = r.json()["id"]
    assert mid.startswith("msg-") and r.json()["delivery"] == "next-run"
    rec = read_json(inbox / f"{mid}.json")
    assert rec["text"] == "check the portals" and rec["source"] == "web-routine-queue"
    assert c.post("/api/routines/apir/messages", data={"text": "  "}).status_code == 400
    assert c.post("/api/routines/nope/messages", data={"text": "x"}).status_code == 404

    ts0 = rec["ts"]
    assert c.put(f"/api/routines/apir/messages/{mid}",
                 json={"text": "check the portals FIRST"}).status_code == 200
    rec = read_json(inbox / f"{mid}.json")
    assert rec["text"] == "check the portals FIRST"
    assert rec["ts"] == ts0 and rec["edited"]           # same file, edit stamped
    assert len(list(inbox.glob("msg-*.json"))) == 1
    assert c.put(f"/api/routines/apir/messages/{mid}", json={"text": ""}).status_code == 400

    assert c.delete(f"/api/routines/apir/messages/{mid}").status_code == 200
    assert list(inbox.glob("msg-*.json")) == []
    # gone = consumed = immutable
    assert c.put(f"/api/routines/apir/messages/{mid}", json={"text": "x"}).status_code == 404
    assert c.delete(f"/api/routines/apir/messages/{mid}").status_code == 404


def test_what_waits_for_the_next_run_is_never_promised_to_the_live_one(client, monkeypatch):
    """A live run takes only its own channels at a turn boundary, so a queued message, a bug
    report and self-audit feedback answer `next-run` while it works, and editing a message that a
    live run WILL take answers `mid-run`."""
    c, tmp = client
    monkeypatch.setattr(c.app.state.runner, "is_active", lambda home, slug: home == "routines")
    said = c.post("/api/routines/apir/messages", data={"text": "for the next run"}).json()
    assert said["delivery"] == "next-run"
    edited = c.put(f"/api/routines/apir/messages/{said['id']}", json={"text": "reworded"})
    assert edited.json()["delivery"] == "next-run"
    bug = c.post("/api/routines/apir/bug-reports", json={"text": "it broke"})
    assert bug.json()["delivery"] == "next-run"

    (tmp / "routines" / "self-audit").mkdir()
    noted = c.post("/api/audit/feedback", json={"kind": "general", "text": "look here"})
    assert noted.status_code == 200 and noted.json()["delivery"] == "next-run"

    live = inbox_mod.file_message(tmp / "routines" / "apir", "to this run", via="web").stem
    edited = c.put(f"/api/routines/apir/messages/{live}", json={"text": "to this run, now"})
    assert edited.json()["delivery"] == "mid-run"


def test_a_bug_report_is_a_ledger_row_and_one_delivery(client):
    """The console's report-as-bug files a REPORT in the operator's name — an id to answer to —
    whose delivery is the inbox file a run reads, so nothing is queued twice."""
    c, tmp = client
    r = c.post("/api/routines/apir/bug-reports", json={"text": "run apir:1, turn 2\nit broke"})
    assert r.status_code == 200
    [row] = ledger.read_reports(ledger.reports_path(tmp / "routines"))
    assert (row["id"], row["routine"], row["target"]) == (r.json()["report"], "operator", "apir")
    assert row["title"] == "run apir:1, turn 2" and row["detail"].endswith("it broke")
    [queued] = (tmp / "routines" / "apir" / "inbox").glob("*.json")
    assert read_json(queued)["report"] == row["id"]
    assert c.post("/api/routines/apir/bug-reports", json={"text": " "}).status_code == 400
    assert c.post("/api/routines/nope/bug-reports", json={"text": "x"}).status_code == 404


def test_inbox_edit_keeps_engine_keys_and_drops_feedback_fields(client):
    """An edit rewrites `text` only: engine keys (`report`/`from` — delivery stamping
    matches on them) survive, while structured reviewer-feedback fields (they describe the
    OLD text) are dropped. `answer-*` files are unreachable by id pattern."""
    c, tmp = client
    inbox = tmp / "routines" / "apir" / "inbox"
    (inbox / "msg-rep-R9.json").write_text(json.dumps(
        {"text": "REPORT R9 from routine `peer`", "ts": "t", "via": "report",
         "report": "R9", "from": "peer", "kind": "comment", "raw": "old"}), encoding="utf-8")

    assert c.put("/api/routines/apir/messages/msg-rep-R9",
                 json={"text": "amended delivery text"}).status_code == 200
    rec = read_json(inbox / "msg-rep-R9.json")
    assert rec["report"] == "R9" and rec["from"] == "peer" and rec["via"] == "report"
    assert "kind" not in rec and "raw" not in rec

    (inbox / "answer-q1.json").write_text('{"text": "yes"}', encoding="utf-8")
    assert c.delete("/api/routines/apir/messages/answer-q1").status_code == 404
    assert (inbox / "answer-q1.json").exists()


def test_an_edit_racing_the_drain_never_resurrects_the_consumed_message(client, monkeypatch):
    """A drain that takes the file between the edit's resolve and its write must turn the
    edit into a 404, not a rewrite: `atomic_write` CREATES a missing path, so the old
    resolve-then-write re-queued the consumed message and the run received it twice."""
    from rsched.messages import inbox as inbox_mod
    from rsched.web.routines import queued_messages

    c, tmp = client
    rdir = tmp / "routines" / "apir"
    mid = c.post("/api/routines/apir/messages", data={"text": "once"}).json()["id"]
    resolve = queued_messages.queued_message

    def resolve_then_drain(*args, **kwargs):
        found = resolve(*args, **kwargs)
        inbox_mod.drain_messages(rdir, rdir / "runs" / "r1" / "consumed")   # the run boots
        return found

    monkeypatch.setattr(queued_messages, "queued_message", resolve_then_drain)
    r = c.put(f"/api/routines/apir/messages/{mid}", json={"text": "edited"})
    assert r.status_code == 404
    assert list((rdir / "inbox").glob("msg-*.json")) == []        # not re-queued


def test_outbox_retract(client):
    """The outbox's ONE write: retracting a not-yet-consumed addressed report unlinks the
    delivery from the target's inbox and appends a `retracted` ledger event — the row
    leaves the outbox, reads `dropped` on the Messages page, and a consumed or foreign
    report refuses."""
    c, tmp = client
    home = tmp / "routines"
    (home / "self-audit").mkdir()      # /api/items keys "exists" off this dir
    peer = home / "peer"
    _, rid, _ = ledger.file_report(home, routine="apir", run_id="apir:1", title="hand-off",
                                 detail="d", target="peer", target_dir=peer)
    _, rid2, _ = ledger.file_report(home, routine="apir", run_id="apir:1", title="landed",
                                  detail="d", target="peer", target_dir=peer)
    ledger.stamp_delivered(home, [{"report": rid2}], run_id="peer:2")

    assert [m["report"] for m in c.get("/api/routines/apir/messages").json()["outbox"]] == [rid]
    r = c.delete(f"/api/routines/apir/outbox/{rid}")
    assert r.status_code == 200
    assert not (peer / "inbox" / f"msg-rep-{rid}.json").exists()
    data = c.get("/api/routines/apir/messages").json()
    assert data["outbox"] == []                        # retracted: neither waiting nor consumed
    assert [m["report"] for m in data["received"]] == [rid2]
    assert next(i for i in c.get("/api/items").json()["items"]
                if i["id"] == rid)["status"] == "dropped"

    assert c.delete(f"/api/routines/apir/outbox/{rid}").status_code == 409   # already retracted
    assert c.delete(f"/api/routines/apir/outbox/{rid2}").status_code == 409  # already picked up
    assert c.delete(f"/api/routines/peer/outbox/{rid2}").status_code == 404  # not the filer
    assert c.delete("/api/routines/apir/outbox/R99").status_code == 404


def test_an_inbox_message_carries_its_attachments_and_serves_them_back(client):
    """D275: the inbox composer takes FILES, the way a conversation message already does.
    The uploads land in the ROUTINE dir's `attachments/` (so the rels resolve for read_file
    / view_image inside the run's own working dir), the record carries them under
    `attachments` — which is what drives the engine's auto-attach — the text carries the
    `[attached files]` block, and each one is served back for the Messages page."""
    from rsched.messages.inbox import drain_messages

    c, tmp = client
    rdir = tmp / "routines" / "apir"

    r = c.post("/api/routines/apir/messages", data={"text": "look at this\r\n"},
               files=[("files", ("shot.png", b"\x89PNG-bytes", "image/png")),
                      ("files", ("notes.txt", b"plain", "text/plain"))])
    assert r.status_code == 200, r.text
    rels = r.json()["attachments"]
    assert len(rels) == 2 and all(rel.startswith("attachments/") for rel in rels)

    rec = read_json(rdir / "inbox" / f"{r.json()['id']}.json")
    assert rec["attachments"] == rels and rec["source"] == "web-routine-queue"
    assert rec["text"].startswith("look at this")
    assert "[attached files" in rec["text"] and rels[0] in rec["text"]
    assert (rdir / rels[0]).read_bytes() == b"\x89PNG-bytes"

    # an EDIT rewrites `text` only, and the `[attached files]` block lives in the text — so
    # the rels must survive on the record, or rewording a message would strip its files from
    # the run (the engine reads them off the record, and so does the page)
    assert c.put(f"/api/routines/apir/messages/{r.json()['id']}",
                 json={"text": "actually: compare it with yesterday's"}).status_code == 200
    rec = read_json(rdir / "inbox" / f"{r.json()['id']}.json")
    assert rec["attachments"] == rels and rec["text"] == "actually: compare it with yesterday's"

    # the run really receives them: the drain reads `attachments` off ANY msg-* record
    # (messages/inbox.py), so this channel needed nothing engine-side
    drained = drain_messages(rdir, rdir / "runs" / "r1" / "consumed")
    assert [d["attachments"] for d in drained] == [rels]

    for rel in rels:
        got = c.get("/api/routines/apir/attachment", params={"path": rel})
        assert got.status_code == 200, got.text
        assert got.content == (rdir / rel).read_bytes()


def test_the_attachment_route_serves_attachments_and_nothing_else(client):
    """Path confinement IS this route (the conversation file route's property, kept): only
    `attachments/` is reachable and the check is made on the RESOLVED path, so a traversal
    out of it answers 400 instead of handing over the routine's own config. A deliverable
    stays on the `artifact` route — one route, one allowed dir."""
    c, tmp = client
    rdir = tmp / "routines" / "apir"
    (rdir / "attachments").mkdir(parents=True, exist_ok=True)
    (rdir / "attachments" / "ok.txt").write_text("fine", encoding="utf-8")
    (rdir / "artifacts").mkdir(parents=True, exist_ok=True)
    (rdir / "artifacts" / "deliverable.md").write_text("mine", encoding="utf-8")

    assert c.get("/api/routines/apir/attachment",
                 params={"path": "attachments/ok.txt"}).content == b"fine"
    for bad in ("attachments/../routine.yaml", "routine.yaml", "artifacts/deliverable.md",
                "/etc/passwd", "attachments/../../peer/attachments/x.png"):
        assert c.get("/api/routines/apir/attachment",
                     params={"path": bad}).status_code == 400, bad
    assert c.get("/api/routines/apir/attachment",
                 params={"path": "attachments/gone.png"}).status_code == 404
    assert c.get("/api/routines/nope/attachment",
                 params={"path": "attachments/ok.txt"}).status_code == 404


def test_an_attachment_with_no_words_is_a_message(client):
    """The D275 decision, pinned: dragging a screenshot in and saying nothing is a REAL
    message, so an attachment-only POST is ALLOWED and the `[attached files]` block becomes
    the body. It may not be left empty — `messages/inbox.drain_messages` injects only a record
    with a truthy `text`, so an empty-text record would be logged "not a message file" and
    consumed without the run ever seeing the file, which reads as a broken upload. Nothing
    at all (no words, no file) is still the 400 it is today."""
    from rsched.messages.inbox import drain_messages

    c, tmp = client
    rdir = tmp / "routines" / "apir"

    r = c.post("/api/routines/apir/messages",
               files=[("files", ("screenshot.png", b"img", "image/png"))])
    assert r.status_code == 200, r.text
    rec = read_json(rdir / "inbox" / f"{r.json()['id']}.json")
    assert rec["text"].startswith("[attached files")      # never an empty body
    assert rec["attachments"] == r.json()["attachments"]

    drained = drain_messages(rdir, rdir / "runs" / "r2" / "consumed")
    assert len(drained) == 1 and drained[0]["attachments"] == rec["attachments"]

    assert c.post("/api/routines/apir/messages", data={"text": " "}).status_code == 400
