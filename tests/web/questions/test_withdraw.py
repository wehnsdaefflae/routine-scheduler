"""The asking routine's own two dispositions of its open card: taken back, or replaced by a newer
one."""

import pytest

from decision_builders import pending_question
from rsched.core.paths import atomic_write_json, read_json
from rsched.messages import questions, withdraw
from rsched.readmodels.decisions import window
from run_builders import mk_run
from servers import authed_client, make_test_server


@pytest.fixture
def client(tmp_path, make_routine):
    make_routine(slug="apir")
    with authed_client(make_test_server(tmp_path)) as c:
        yield c, tmp_path


def _pending(tmp_path, qid, question="Build the thing?", **extra):
    return pending_question(tmp_path / "routines" / "apir", qid, question=question, **extra)


def _archived(tmp_path, qid):
    return read_json(tmp_path / "routines" / "apir" / "questions" / "answered" / f"{qid}.json")


def _row(client, qid, settled=20):
    items = client.get(f"/api/questions?settled={settled}").json()["items"]
    return next((q for q in items if q["qid"] == qid), None)


def test_a_retraction_takes_the_card_back_and_states_the_reason(client):
    """A routine that disproves its own premise withdraws the card instead of filing a second one
    correcting it, and the reason stands where the card was."""
    c, tmp = client
    pending = _pending(tmp, "q-w1")

    r = c.post("/api/questions/q-w1/retract",
               json={"reason": "the log line it rested on was my own test fixture"})
    assert r.status_code == 200
    body = r.json()
    assert body["withdrawn"] is True
    assert body["retracted"]["reason"] == "the log line it rested on was my own test fixture"
    assert body["retracted"]["ts"]

    assert not pending.exists()                      # off the page
    rec = _archived(tmp, "q-w1")                     # and kept as history
    assert rec["withdrawn"] is True
    assert rec["question"] == "Build the thing?"
    assert rec["retracted"]["reason"].startswith("the log line")
    # NO answer: nobody spoke. A run told its question was answered would act on words that
    # do not exist, and the receipt card must not offer to revise them.
    assert "answered" not in rec and "answer" not in rec


def test_a_withdrawal_writes_no_answer_and_reaches_no_run(client):
    """The whole distinction from a decline, which DOES write the ordinary answer payload."""
    c, tmp = client
    _pending(tmp, "q-w2")
    assert c.post("/api/questions/q-w2/retract", json={}).status_code == 200

    routine_dir = tmp / "routines" / "apir"
    assert not (routine_dir / "inbox" / "answer-q-w2.json").exists()
    assert questions.collect_deferred_answers(routine_dir, tmp / "run" / "consumed") == []
    assert questions.open_questions(routine_dir) == []


def test_a_supersession_names_the_card_that_is_live_now(client):
    """One live card per matter: the old one stays in history, stamped with its carrier."""
    c, tmp = client
    _pending(tmp, "q-old", question="Raise the budget to 600?")
    _pending(tmp, "q-new", question="Raise the budget to 450?")

    r = c.post("/api/questions/q-old/supersede",
               json={"by": "q-new", "reason": "450 is what the measurement supports"})
    assert r.status_code == 200
    fold = r.json()["superseded_by"]
    assert fold["by"] == "q-new"
    assert fold["reason"] == "450 is what the measurement supports"

    rec = _archived(tmp, "q-old")
    assert rec["withdrawn"] is True and rec["superseded_by"]["by"] == "q-new"
    assert rec["superseded_by"]["by"] == "q-new"
    # the carrier is untouched and still open — it is the live card
    assert (tmp / "routines" / "apir" / "questions" / "pending" / "q-new.json").exists()


def test_a_supersession_refuses_a_carrier_that_is_not_an_open_card(client):
    """A retraction may leave the matter with no card; a supersession must not. A carrier
    that is settled, withdrawn or imaginary would leave the operator with neither."""
    c, tmp = client
    _pending(tmp, "q-s1")
    r = c.post("/api/questions/q-s1/supersede", json={"by": "q-ghost"})
    assert r.status_code == 400
    assert "q-ghost" in r.json()["detail"]
    # refused means refused: the card is still open
    assert (tmp / "routines" / "apir" / "questions" / "pending" / "q-s1.json").exists()
    assert _archived(tmp, "q-s1") is None

    assert c.post("/api/questions/q-s1/supersede", json={"by": "q-s1"}).status_code == 400
    assert c.post("/api/questions/q-s1/supersede", json={}).status_code == 422


def test_a_supersession_refuses_a_carrier_that_is_already_settled(client):
    """A withdrawn card is still a row of the catalog's settled tail, and it is no live card."""
    c, tmp = client
    _pending(tmp, "q-gone")
    _pending(tmp, "q-s2")
    assert c.post("/api/questions/q-gone/retract", json={}).status_code == 200
    r = c.post("/api/questions/q-s2/supersede", json={"by": "q-gone"})
    assert r.status_code == 400 and "q-gone" in r.json()["detail"]
    assert (tmp / "routines" / "apir" / "questions" / "pending" / "q-s2.json").exists()


@pytest.mark.parametrize(("route", "body"), [
    ("retract", {"reason": "second thoughts"}),
    ("supersede", {"by": "q-live"}),
    ("answer", {"text": "go ahead"}),
    ("decline", {}),
])
def test_a_withdrawn_card_takes_no_further_act(client, route, body):
    """A stale tab still offers its buttons: a second withdrawal would overwrite the first one's
    reason, and an answer would be acknowledged and then read by no run."""
    c, tmp = client
    _pending(tmp, "q-wd")
    _pending(tmp, "q-live")
    assert c.post("/api/questions/q-wd/retract", json={"reason": "first"}).status_code == 200
    assert c.post(f"/api/questions/q-wd/{route}", json=body).status_code == 409
    assert _archived(tmp, "q-wd")["retracted"]["reason"] == "first"
    assert not (tmp / "routines" / "apir" / "inbox" / "answer-q-wd.json").exists()


def test_an_unknown_or_audit_record_cannot_be_withdrawn(client):
    """An audit decision lives in the self-audit report, not as a record."""
    c, _ = client
    assert c.post("/api/questions/q-nope/retract", json={}).status_code == 404
    assert c.post("/api/questions/audit:D1/retract", json={}).status_code == 404
    assert c.post("/api/questions/audit:D1/supersede", json={"by": "q-x"}).status_code == 404


def test_a_queued_answer_wins_over_a_late_withdrawal(client):
    """The operator has spoken and no run has read it yet: withdrawing would delete the one copy
    of those words."""
    c, tmp = client
    _pending(tmp, "q-w3")
    assert c.post("/api/questions/q-w3/answer", json={"text": "yes, do it"}).status_code == 200

    assert c.post("/api/questions/q-w3/retract", json={}).status_code == 409
    assert c.post("/api/questions/q-w3/supersede", json={"by": "q-w3b"}).status_code == 409
    ans = read_json(tmp / "routines" / "apir" / "inbox" / "answer-q-w3.json")
    assert ans["text"] == "yes, do it"               # his own answer is intact
    assert _archived(tmp, "q-w3") is None            # and no withdrawal row was written


def test_a_blocking_card_is_deferred_not_withdrawn(client):
    """The live run it parks IS the asker, which would be left waiting for a card that is gone."""
    c, tmp = client
    routines = tmp / "routines"
    mk_run(routines / "apir", "20260708-110000", "waiting_user", turn=2,
           question={"qid": "q-blk", "question": "Ship it?", "options": []})
    _pending(tmp, "q-blk", question="Ship it?", mode="blocking", asked="20260708-110000")

    r = c.post("/api/questions/q-blk/retract", json={})
    assert r.status_code == 400
    assert "defer" in r.json()["detail"]
    assert (routines / "apir" / "questions" / "pending" / "q-blk.json").exists()


def test_a_withdrawn_card_reads_as_history_on_the_page(client):
    """The row leaves the open set and arrives in the settled archive carrying the reason in
    place of an answer."""
    c, tmp = client
    _pending(tmp, "q-w4", question="Rebuild the exporter?")
    c.post("/api/questions/q-w4/retract", json={"reason": "the exporter was already fixed"})

    assert _row(c, "q-w4", settled=0) is None        # not among the open rows
    row = _row(c, "q-w4")
    assert row is not None and row["settled"] is True
    assert row["withdrawn"] is True
    assert row["retracted"]["reason"] == "the exporter was already fixed"
    # the wire cuts a settled row to SETTLED_FIELDS, so the three keys have to be declared
    # there or the history card is a decision with no account of what became of it
    assert set(row) <= window.SETTLED_FIELDS
    for key in (withdraw.WITHDRAWN, withdraw.RETRACTED, withdraw.SUPERSEDED_BY):
        assert key in window.SETTLED_FIELDS


def test_a_withdrawn_card_is_never_re_queued_by_a_revision(client):
    """`revise_answer` re-queues a consumed decision from its archive, and a withdrawal row is
    not an answer: re-queued, the card would be open again."""
    c, tmp = client
    _pending(tmp, "q-w5")
    assert c.post("/api/questions/q-w5/retract", json={}).status_code == 200

    assert c.post("/api/questions/q-w5/revise", json={"text": "actually yes"}).status_code == 404
    routine_dir = tmp / "routines" / "apir"
    assert questions.open_questions(routine_dir) == []
    with pytest.raises(LookupError):
        questions.revise_answer(routine_dir, "q-w5", "actually yes")


def test_a_late_answer_file_cannot_resurrect_a_withdrawn_question(client):
    """`_reanswered` recovers an ask from the archive, so an answer landing late would be
    DELIVERED and overwrite the record of what became of the card."""
    c, tmp = client
    _pending(tmp, "q-w6")
    assert c.post("/api/questions/q-w6/retract", json={"reason": "premise gone"}).status_code == 200

    routine_dir = tmp / "routines" / "apir"
    atomic_write_json(routine_dir / "inbox" / "answer-q-w6.json",
                      {"qid": "q-w6", "text": "go ahead", "source": "web"})
    assert questions.collect_deferred_answers(routine_dir, tmp / "run" / "consumed") == []
    rec = _archived(tmp, "q-w6")
    assert rec["withdrawn"] is True and "answered" not in rec
    assert rec["retracted"]["reason"] == "premise gone"
