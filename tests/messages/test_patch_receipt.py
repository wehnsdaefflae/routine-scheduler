"""What became of the settings change a question carried: applied, dismissed, or not ruled on yet.
Answering never applies one, so the record and the asking run are both told which it was."""

from __future__ import annotations

import pytest

from decision_builders import pending_question
from rsched.core.paths import read_json
from rsched.engine.prompt.digest import state_digest
from rsched.messages import answerfile, patchreceipt, questions, withdraw
from servers import authed_client, make_test_server

QID = "q-20261021-013505-40"
PATCH = {"budgets": {"max_turns": 600}}
#: A question one routine asked about another's settings, as it is stored: the patch body names no
#: routine, because the target was taken out of it when the question was filed.
CROSS = {"qid": QID, "routine": "asker", "config_target": "target", "config_patch": PATCH}


def _told(routine_dir, verdict: dict, **asked) -> str:
    """The digest of the run that boots after "Ok" was filed with `verdict` on it."""
    pending_question(routine_dir, QID, question="Raise my turn budget?", **asked)
    answerfile.write(routine_dir, QID, {"text": "Ok", "source": "web", **verdict})
    pairs = questions.collect_deferred_answers(routine_dir, routine_dir / "consumed")
    return state_digest(routine_dir, pairs, [])


VERDICTS = {
    "config_patch APPLIED": patchreceipt.receipt(CROSS, applied=True),
    "config_patch NOT APPLIED": patchreceipt.receipt(CROSS),
    "config_patch DISMISSED": patchreceipt.dismissal(CROSS),
}


@pytest.mark.parametrize(("verdict", "says"), [
    ("config_patch APPLIED", "is live on target; plan on the new value"),
    ("config_patch NOT APPLIED", "read the live value before planning on it (target is unchanged)"),
    ("config_patch DISMISSED", "it will not be applied (target keeps its old value)"),
])
def test_the_asking_run_is_told_which_of_the_three_it_was(tmp_path, verdict, says):
    """"Ok" alone reads as a yes, and a run that believed it would plan on a value nobody set. No
    verdict borrows another's words: a run told to wait for a click that will not come proposes
    the same change for ever. The archive keeps the verdict for the settled card."""
    digest = _told(tmp_path, VERDICTS[verdict], config_patch=PATCH)
    assert "A: Ok" in digest and says in digest
    assert [said for said in VERDICTS if said in digest] == [verdict]
    assert "asker" not in digest
    (row,) = questions.answered_questions(tmp_path)
    assert row[patchreceipt.APPLIED] is (verdict == "config_patch APPLIED")
    assert bool(row.get(patchreceipt.DISMISSED)) is (verdict == "config_patch DISMISSED")


def test_a_superseded_change_is_neither_open_nor_answerable(tmp_path):
    """The card was replaced by another, so its change is no longer on offer: a late answer to it
    reaches no run, and no page asks for a ruling."""
    record = read_json(pending_question(tmp_path, QID, config_patch=PATCH))
    row = questions.archive_withdrawn(tmp_path, QID, record,
                                      withdraw.stamp("replaced by q-2", by="q-2"),
                                      key=withdraw.SUPERSEDED_BY)
    questions.drop_pending(tmp_path, QID)
    answerfile.write(tmp_path, QID, {"text": "Ok", **patchreceipt.receipt(CROSS)})
    assert questions.open_questions(tmp_path) == []
    assert questions.collect_deferred_answers(tmp_path, tmp_path / "consumed") == []
    assert not patchreceipt.unruled({**read_json(row), "answered": True,
                                     patchreceipt.APPLIED: False})


def test_an_answer_to_a_plain_question_says_nothing_of_a_change(tmp_path):
    digest = _told(tmp_path, {})
    assert "- Q: Raise my turn budget?\n  A: Ok" in digest and "config_patch" not in digest
    plain = {"qid": QID, "routine": "asker"}
    assert patchreceipt.receipt(plain) == patchreceipt.dismissal(plain) == {}


@pytest.mark.parametrize(("record", "target"), [
    (CROSS, "target"),
    ({"routine": "asker", "config_patch": PATCH}, "asker"),
    ({**CROSS, "config_patch": {"routine": "in-body", **PATCH}}, "in-body"),
])
def test_the_verdict_names_the_routine_the_change_is_for(record, target):
    """Not whoever asked: a verdict naming the wrong routine is false in every clause. A question
    about the asker's own settings names no other target."""
    assert patchreceipt.receipt(record)[patchreceipt.TARGET] == target
    assert patchreceipt.dismissal(record)[patchreceipt.TARGET] == target


# ---- a question still open -------------------------------------------------------------------

@pytest.mark.parametrize(("target", "says"), [
    ({"config_target": "target"}, "(target still holds the old value)"), ({}, "NOT yet applied —")])
def test_an_open_question_names_the_one_control_that_applies_its_change(tmp_path, target, says):
    """Or a run waits quietly for prose to do it. It is no verdict, so it uses no verdict's words,
    and a change to the asker's own settings names nobody."""
    digest = state_digest(tmp_path, [], [
        {"qid": QID, "question": "Raise it?", "asked": "20261021", "config_patch": PATCH, **target}])
    assert "Raise it?" in digest and "approve & apply" in digest and says in digest
    assert not [said for said in VERDICTS if said in digest]


def test_an_open_question_with_no_change_names_no_control(tmp_path):
    digest = state_digest(tmp_path, [], [
        {"qid": "q-plain", "question": "Which folder?", "asked": "20261021"}])
    assert "Which folder?" in digest
    assert "approve & apply" not in digest and "config_patch" not in digest


# ---- the routes that record a verdict --------------------------------------------------------

@pytest.fixture
def asked(tmp_path, make_routine):
    """A routine asking for a change, behind its app: (client, its dir)."""
    d = make_routine(slug="apir")
    pending_question(d, QID, config_patch=PATCH)
    with authed_client(make_test_server(tmp_path)) as c:
        yield c, d


def _row(client) -> dict:
    page = client.get("/api/questions", params={"settled": 5}).json()
    return next(q for q in page["items"] if q["qid"] == QID)


@pytest.mark.parametrize("applied", [True, False])
def test_an_answer_records_whether_the_apply_control_ran(asked, applied):
    """The control applies the change and THEN posts an ordinary answer, saying so: that signal and
    nothing in the prose decides, for the run's file and the page's row alike."""
    c, d = asked
    r = c.post(f"/api/questions/{QID}/answer", json={
        "text": "approved & applied", **({"config_patch_applied": True} if applied else {})})
    assert r.status_code == 200, r.text
    for said in (r.json(), answerfile.read(d, QID), _row(c)):
        assert said[patchreceipt.APPLIED] is applied
    assert _row(c)["answered"] is True
    note = answerfile.read(d, QID)[patchreceipt.NOTE]
    assert note == (patchreceipt.APPLIED_NOTE if applied else patchreceipt.NOT_APPLIED_NOTE)


@pytest.mark.parametrize("consumed", [False, True])
def test_a_dismissal_is_recorded_wherever_the_answer_is_now(asked, consumed):
    """In the queued answer until a run takes it, in the archive afterwards: on one of them alone
    the row would come back to be ruled on again. The person's words are not rewritten."""
    c, d = asked
    c.post(f"/api/questions/{QID}/answer", json={"text": "keep it — measure later"})
    if consumed:
        questions.collect_deferred_answers(d, d / "consumed")
    r = c.post(f"/api/questions/{QID}/patch-dismissed")
    assert r.status_code == 200, r.text
    assert r.json()[patchreceipt.DISMISSED] is True and r.json()["recorded"]
    if consumed:
        (stored,) = questions.answered_questions(d)
        assert stored["answer"] == "keep it — measure later"
    else:
        stored = answerfile.read(d, QID)
        assert stored["text"] == "keep it — measure later"
    for said in (stored, _row(c)):
        assert said[patchreceipt.DISMISSED] is True and said[patchreceipt.APPLIED] is False
    assert not patchreceipt.unruled(_row(c))


def test_there_is_nothing_to_dismiss_on_a_plain_question(asked):
    c, d = asked
    pending_question(d, "q-bare")
    c.post("/api/questions/q-bare/answer", json={"text": "the second one"})
    assert c.post("/api/questions/q-bare/patch-dismissed").status_code == 400
