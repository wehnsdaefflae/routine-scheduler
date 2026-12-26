"""The first-class no: `POST /questions/{qid}/decline` files a refusal every reader takes as a
value."""

import pytest

from decision_builders import pending_question
from rsched.core.paths import read_json
from rsched.messages import decline, patchreceipt, questions
from run_builders import mk_run
from servers import authed_client, make_test_server


@pytest.fixture
def client(tmp_path, make_routine):
    make_routine(slug="apir")
    with authed_client(make_test_server(tmp_path)) as c:
        yield c, tmp_path


def _pending(tmp_path, qid, question="Build the thing?", **extra):
    return pending_question(tmp_path / "routines" / "apir", qid, question=question, **extra)


def test_decline_files_a_refusal_and_closes_the_item(client):
    """The refusal has the answer route's payload shape, so a run drains it unchanged, and the
    item leaves the open set as DECLINED."""
    c, tmp = client
    _pending(tmp, "q-n1")

    r = c.post("/api/questions/q-n1/decline", json={"reason": "we do not want it"})
    assert r.status_code == 200
    body = r.json()
    assert body["declined"] is True and body["decision"] == "declined"

    # the SAME answer payload shape the answer route writes — so `collect_deferred_answers`
    # drains it unchanged and no new consumption path exists
    ans = read_json(tmp / "routines" / "apir" / "inbox" / "answer-q-n1.json")
    assert ans["decision"] == "declined"
    assert ans["qid"] == "q-n1" and ans["source"] == "web" and ans["ts"]
    assert ans["reason"] == "we do not want it"
    assert ans["intermediate"] is False
    assert decline.PHRASE in ans["text"] and "we do not want it" in ans["text"]

    # …and the open set says it as a VALUE, which is what makes the card a refusal rather
    # than an answer that happens to read like one
    row = next(q for q in c.get("/api/questions").json()["items"] if q["qid"] == "q-n1")
    assert row["answered"] is True
    assert row["decision"] == "declined"
    assert row["reason"] == "we do not want it"


def test_decline_without_a_reason_still_states_the_refusal(client):
    """The phrase alone has to be unambiguous: it is what every surface renders after a bare
    click."""
    c, tmp = client
    _pending(tmp, "q-n2")
    assert c.post("/api/questions/q-n2/decline", json={}).status_code == 200
    ans = read_json(tmp / "routines" / "apir" / "inbox" / "answer-q-n2.json")
    assert ans["decision"] == "declined" and ans["reason"] == ""
    assert ans["text"] == f"{decline.PHRASE}."


def test_decline_refuses_an_access_request_and_names_the_typed_decision(client):
    """The engine reads `deny_now` and `deny_forever`; a question's word would be held as chatter
    while a blocking request kept waiting."""
    c, tmp = client
    _pending(tmp, "q-req", question="May I write ~/project?", request=["fs-write:~/project"])
    r = c.post("/api/questions/q-req/decline", json={})
    assert r.status_code == 400
    assert "deny_now" in r.json()["detail"]
    assert not (tmp / "routines" / "apir" / "inbox" / "answer-q-req.json").exists()


def test_decline_404s_an_unknown_record_and_409s_a_queued_answer(client):
    c, tmp = client
    assert c.post("/api/questions/q-nope/decline", json={}).status_code == 404
    # an AUDIT decision lives in the report, not as a record — it can no more be declined
    # than it can be snoozed or deferred
    assert c.post("/api/questions/audit:D1/decline", json={}).status_code == 404
    _pending(tmp, "q-n3")
    assert c.post("/api/questions/q-n3/answer", json={"text": "yes, do it"}).status_code == 200
    assert c.post("/api/questions/q-n3/decline", json={}).status_code == 409
    # the operator's own answer is intact — a late decline click never overwrites it
    ans = read_json(tmp / "routines" / "apir" / "inbox" / "answer-q-n3.json")
    assert ans["text"] == "yes, do it" and "decision" not in ans


def test_declining_a_patch_carrying_decision_dismisses_the_patch(client):
    """A no to the decision is a no to its `config_patch`: merely not applied, the row would wait
    among the unapplied ones as if nobody had ruled."""
    c, tmp = client
    _pending(tmp, "q-n4", config_patch={"routine": "apir", "budgets": {"max_turns": 600}})
    assert c.post("/api/questions/q-n4/decline", json={}).status_code == 200
    ans = read_json(tmp / "routines" / "apir" / "inbox" / "answer-q-n4.json")
    assert ans["config_patch_applied"] is False
    assert ans["config_patch_dismissed"] is True
    assert ans["config_patch_note"] == patchreceipt.DISMISSED_NOTE
    assert ans["config_patch_target"] == "apir"
    row = next(q for q in c.get("/api/questions").json()["items"] if q["qid"] == "q-n4")
    assert not patchreceipt.unruled(row), row


def test_a_blocking_record_can_be_declined_too(client):
    """The parked run is owed an answer, and no is one."""
    c, tmp = client
    routines = tmp / "routines"
    mk_run(routines / "apir", "20260708-110000", "waiting_user", turn=2,
           question={"qid": "q-blk", "question": "Ship it?", "options": []})
    _pending(tmp, "q-blk", question="Ship it?", mode="blocking", asked="20260708-110000")
    r = c.post("/api/questions/q-blk/decline", json={"reason": "not this week"})
    assert r.status_code == 200 and r.json()["mode"] == "blocking"
    ans = read_json(routines / "apir" / "inbox" / "answer-q-blk.json")
    assert ans["decision"] == "declined"
    # the head word of the phrase is an explicit decline, so a blocking APPROVAL record is
    # SETTLED by it rather than held as chatter (engine/asks/replies._DECLINE_WORDS)
    assert ans["text"].split()[0].strip(".,") == "declined"


def test_declining_a_report_born_decision_tells_the_routine_that_owes_the_work(client,
                                                                               make_routine):
    """A report with options routes WORK to one routine and asks the operator the question. The
    target cannot learn an answer filed into someone else's inbox."""
    c, tmp = client
    make_routine(slug="owner")
    _pending(tmp, "q-rep", question="Rebuild the exporter?",
             report="R99", report_target="owner")
    assert c.post("/api/questions/q-rep/decline",
                  json={"reason": "not worth it"}).status_code == 200
    queued = list((tmp / "routines" / "owner" / "inbox").glob("msg-*.json"))
    assert len(queued) == 1
    text = read_json(queued[0])["text"]
    assert "R99" in text and "declined" in text and "not worth it" in text


def test_a_consumed_decline_is_still_a_decline_on_the_page(client, tmp_path):
    """Once consumed, the settled card is rebuilt from the archive, which does not go through the
    derivation that reads the inbox file."""
    c, tmp = client
    _pending(tmp, "q-n6", question="Rebuild the exporter?")
    assert c.post("/api/questions/q-n6/decline",
                  json={"reason": "no budget"}).status_code == 200
    rd = tmp / "routines" / "apir"
    questions.collect_deferred_answers(rd, tmp_path / "consumed")      # the asking run boots
    assert not (rd / "inbox" / "answer-q-n6.json").exists()

    archived = read_json(rd / "questions" / "answered" / "q-n6.json")
    assert archived["decision"] == "declined" and archived["reason"] == "no budget"
    settled = c.get("/api/questions", params={"settled": 25}).json()["items"]
    row = next(q for q in settled if q["qid"] == "q-n6")
    assert row["settled"] is True and row["decision"] == "declined"
    assert row["reason"] == "no budget"


def test_the_asking_run_reads_declined_as_a_value(client, tmp_path):
    """The verdict reaches the run as a field, and the digest line says REFUSED in words a model
    cannot take for a go-ahead."""
    c, tmp = client
    _pending(tmp, "q-n5", question="Build the thing?")
    assert c.post("/api/questions/q-n5/decline",
                  json={"reason": "out of scope"}).status_code == 200

    rd = tmp / "routines" / "apir"
    pairs = questions.collect_deferred_answers(rd, tmp_path / "consumed")
    assert len(pairs) == 1
    pair = pairs[0]
    assert pair["question"] == "Build the thing?"
    assert pair["decision"] == "declined" and pair["reason"] == "out of scope"
    line = decline.digest_line(pair)
    assert "declined" in line and "REFUSED" in line and "out of scope" in line
    assert questions.verdict_lines(pair).startswith("\n  ")
    # an ordinary answer gains nothing — no reader learns to expect the field
    assert decline.digest_line({"decision": "allow_now"}) == ""
    assert decline.carry({}, {"text": "sure"}) == {}
