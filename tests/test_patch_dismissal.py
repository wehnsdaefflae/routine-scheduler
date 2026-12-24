"""R3862 — the patch's THIRD disposition: the operator decided AGAINST it. Choosing an option
on a decision card is not submitting its `config_patch`, and the record said nothing about the
second click still being owed: four of his answered config decisions never reached a file, each
for one to ten days. He chose to surface it on the Decisions page rather than leave it silent —
which only works if the band can be CLEARED, because several of the rows that qualify are his
deliberate refusals, and reading his intent out of the answer TEXT is refused by design (the
apply button's canned sentence is already a weak proxy another routine parses). Hence a recorded
dismissal, with its own control and its own route. Split out of `test_patch_receipt.py`, which
owns the applied/not-applied pair and was at the house size bar.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rsched.core.paths import atomic_write_json
from rsched.engine.prompt.composer import state_digest
from rsched.messages import patchreceipt
from rsched.messages.inbox_questions import collect_deferred_answers
from servers import authed_client, make_test_server

QID = "q-20261021-013505-40"
QUESTION = "Raise my turn budget to 600?"


@pytest.fixture
def client(tmp_path, make_routine):
    """The same authed API client the receipt suite builds — the routine `apir` under
    tmp_path/routines, served by a real app."""
    make_routine(slug="apir")
    with authed_client(make_test_server(tmp_path)) as c:
        yield c, tmp_path


def _seed_pair(routine_dir: Path, answer_extra: dict) -> list[dict]:
    """One answered deferred question on disk, collected exactly as a run's boot collects it."""
    atomic_write_json(routine_dir / "questions" / "pending" / f"{QID}.json",
                      {"qid": QID, "question": QUESTION, "options": [], "mode": "deferred",
                       "asked": "20261021-013505",
                       "config_patch": {"budgets": {"max_turns": 600}}})
    atomic_write_json(routine_dir / "inbox" / f"answer-{QID}.json",
                      {"qid": QID, "text": "Ok", "source": "web", "ts": "2026-10-21T04:05:17",
                       **answer_extra})
    consumed = routine_dir / "consumed"
    consumed.mkdir(parents=True, exist_ok=True)
    return collect_deferred_answers(routine_dir, consumed)


def test_a_dismissal_records_a_verdict_without_claiming_the_patch_applied():
    """The two facts a dismissal must keep apart: a verdict now EXISTS (so the row leaves the
    band), and the live value is still the OLD one (so no run plans on the patched value)."""
    match = {"qid": QID, "routine": "config-optimizer", "config_target": "fau",
             "config_patch": {"budgets": {"max_turns": 150}}}
    fields = patchreceipt.dismissal(match)
    assert fields[patchreceipt.DISMISSED] is True
    assert fields[patchreceipt.APPLIED] is False, (
        f"a dismissed patch is NOT an applied one — every reader asking whether the live value "
        f"is the patched one must still read no: {fields}")
    assert fields[patchreceipt.TARGET] == "fau", fields


def test_a_dismissal_of_a_question_with_no_patch_is_nothing():
    """The same rule `receipt` keeps: no patch, no fields, so no reader learns to expect a
    patch verdict on an ordinary answer."""
    assert patchreceipt.dismissal({"qid": QID, "routine": "uir"}) == {}


def test_the_dismissed_sentence_refuses_the_words_of_the_other_two_verdicts():
    """What a run reads mid-turn. The unapplied line ends by naming the apply button as still
    available — the one promise a refused patch may not make, because a run told to wait for a
    click that will not come re-proposes the same change for ever."""
    line = patchreceipt.digest_line(patchreceipt.dismissal(
        {"qid": QID, "routine": "uir", "config_patch": {"budgets": {"max_turns": 150}}}))
    assert "config_patch DISMISSED" in line, line
    assert "decided against" in line and "uir keeps its old value" in line, line
    assert "config_patch APPLIED" not in line, line
    assert "config_patch NOT APPLIED" not in line, (
        f"DISMISSED must outrank the plain unapplied line rather than render beside it: {line}")


def test_a_dismissal_reaches_the_asking_run(make_routine):
    """The whole point of recording it rather than inferring it: the ROUTINE that proposed the
    change learns its proposal was refused, so it stops waiting for a click."""
    d = make_routine(slug="uir")
    pairs = _seed_pair(d, {patchreceipt.APPLIED: False, patchreceipt.TARGET: "uir",
                           patchreceipt.DISMISSED: True})
    assert pairs[0][patchreceipt.DISMISSED] is True, (
        f"the answer pair must carry the dismissal, as the applied flag already rides it: "
        f"{pairs}")
    digest = state_digest(d, pairs, [])
    assert "config_patch DISMISSED" in digest, digest
    assert "NOT APPLIED" not in digest, digest


def test_an_ordinary_unapplied_answer_is_never_read_as_a_dismissal(make_routine):
    """The control, and the reason the field is written only by the control that dismisses:
    ABSENT is the third state — nobody has ruled — and it is the state the band exists to show.
    A run told the operator refused a patch he has merely not clicked would stop proposing
    it."""
    d = make_routine(slug="uir")
    pairs = _seed_pair(d, {patchreceipt.APPLIED: False, patchreceipt.TARGET: "uir"})
    assert patchreceipt.DISMISSED not in pairs[0], pairs
    digest = state_digest(d, pairs, [])
    assert "config_patch NOT APPLIED" in digest, digest
    assert "DISMISSED" not in digest, digest


def test_the_dismiss_route_corrects_both_copies_and_touches_no_answer_text(client):
    """The route, on the live shapes: the queued answer file a run has yet to read AND the
    durable archive the page reads once a run has. A verdict on one copy only would flicker —
    the band cleared until the next read of the other."""
    c, tmp = client
    rd = tmp / "routines" / "apir"
    atomic_write_json(rd / "questions" / "pending" / "q-dismiss.json",
                      {"qid": "q-dismiss", "question": "Raise the turn budget?", "options": [],
                       "asked": "20261021", "mode": "deferred",
                       "config_patch": {"budgets": {"max_turns": 600}}})
    c.post("/api/questions/q-dismiss/answer", json={"text": "keep it high — re-measure later"})

    r = c.post("/api/questions/q-dismiss/patch-dismissed")
    assert r.status_code == 200, r.text
    assert r.json()[patchreceipt.DISMISSED] is True, r.json()
    assert r.json()["recorded"], r.json()

    answer = json.loads((rd / "inbox" / "answer-q-dismiss.json").read_text(encoding="utf-8"))
    assert answer[patchreceipt.DISMISSED] is True, answer
    assert answer[patchreceipt.APPLIED] is False, answer
    assert answer["text"] == "keep it high — re-measure later", (
        f"a dismissal records what became of the PATCH and must not rewrite his words: "
        f"{answer}")
    archive = rd / "questions" / "answered" / "q-dismiss.json"
    if archive.is_file():
        assert json.loads(archive.read_text(encoding="utf-8"))[patchreceipt.DISMISSED] is True

    row = next(q for q in c.get("/api/questions").json()["items"] if q["qid"] == "q-dismiss")
    assert row.get(patchreceipt.DISMISSED) is True, (
        f"the row the page reads must carry the verdict, or the band comes back on reload: "
        f"{row}")
    assert row.get("answered") is True and row.get("answer"), row


def test_the_dismiss_route_refuses_a_question_carrying_no_patch(client):
    """Same refusal as the apply route: there is nothing to report on, and a 200 would record a
    verdict about a patch that never existed."""
    c, tmp = client
    atomic_write_json(tmp / "routines" / "apir" / "questions" / "pending" / "q-bare.json",
                      {"qid": "q-bare", "question": "Which folder?", "options": [],
                       "asked": "20261021", "mode": "deferred"})
    c.post("/api/questions/q-bare/answer", json={"text": "the second one"})
    assert c.post("/api/questions/q-bare/patch-dismissed").status_code == 400
