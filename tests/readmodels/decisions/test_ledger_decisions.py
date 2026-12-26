"""Self-audit's open decisions as question cards: which rows of its ledger still ask, when one counts as
answered, and the per-option proof that keeps an answered one in view until something shows the
work landed."""

from __future__ import annotations

import pytest

from helpers import seed_report
from rsched.core.paths import atomic_write_json
from rsched.messages import proofs
from rsched.readmodels.decisions.ledger import _read_decisions, _valid_proof

OPTIONS = ["build the reader", "leave as-is"]


def _proof(state: str = proofs.OPEN) -> dict:
    """A well-formed two-option proof map, in the shape self-audit files."""
    return {
        "build the reader": {"predicate": "file_contains",
                             "reads": "readmodels/decisions/catalog.py",
                             "category": "routine_act", "state": state},
        "leave as-is": {"predicate": "never", "reads": "nothing",
                        "category": "routine_act", "state": proofs.DECLINED},
    }


@pytest.fixture
def rdir(tmp_path):
    """Self-audit's own directory, in a home of its own."""
    return tmp_path / "routines" / "self-audit"


def _rows(rdir, *decisions: dict, generated: str = "2026-11-14T03:00:00+01:00") -> dict[str, dict]:
    seed_report(rdir, {"generated": generated, "decisions": list(decisions), "findings": []})
    return {row["qid"].removeprefix("audit:"): row for row in _read_decisions(rdir)}


def _decision(did: str = "D900", **fields) -> dict:
    return {"id": did, "title": "Pick", "status": "open", "options": OPTIONS, **fields}


def _answered(rdir, **markers: str) -> None:
    """The durable markers of the operator's clicks, which outlive the messages."""
    atomic_write_json(rdir / "audit" / "decisions-answered.json", markers)


@pytest.mark.parametrize("status", ["addressed", "dropped", "settled", "in_progress", "closed",
                                    "shipped"])
def test_a_decision_already_disposed_of_is_not_asked(rdir, status):
    """Whichever word it was disposed with, or it could be answered the opposite way; one that is open
    beside it still asks."""
    rows = _rows(rdir, _decision("D1", status=status, resolution="did it"), _decision("D9"))
    assert list(rows) == ["D9"]


def test_an_answer_is_compared_with_the_report_as_an_instant(rdir):
    """Across the end of summer time the text of two stamps sorts the wrong way round, and every
    decision answered just after it would be asked again. A report truly newer than the answer
    re-opens it on purpose."""
    answer = "2026-10-25T02:17:47+01:00"
    _answered(rdir, D900=answer)
    row = _rows(rdir, _decision(), generated="2026-10-25T02:40:00+02:00")["D900"]
    assert row["answered"] is True
    row = _rows(rdir, _decision(), generated="2026-10-25T18:00:00+01:00")["D900"]
    assert "answered" not in row


def test_a_queued_answer_is_not_asked_again_by_a_newer_report(rdir):
    """A run rewrites its report while the answer still waits in its inbox: that report has not read
    it. The one beside it, whose message was taken, is open again."""
    _answered(rdir, D315="2026-11-26T08:54:32+01:00", D316="2026-11-26T08:54:26+01:00")
    atomic_write_json(rdir / "inbox" / "msg-audit-decision-a.json",
                      {"text": "[AUDIT decision · D315] selected: a", "kind": "decision",
                       "target": "D315", "choice": "a", "via": "web-audit",
                       "ts": "2026-11-26T08:54:32+01:00"})
    rows = _rows(rdir, _decision("D315"), _decision("D316"), generated="2026-11-26T08:56:08+01:00")
    assert (rows["D315"].get("answered"), rows["D316"].get("answered")) == (True, None)


@pytest.mark.parametrize(("state", "unproven"), [(proofs.IN_PROGRESS, True),
                                                 (proofs.POSITIVE, False)])
def test_an_answered_decision_stays_unproven_until_an_option_proves_true(rdir, state, unproven):
    """Answered, and nothing yet shows that the work landed; once something does the row is done, or
    the band fills up and stops being read."""
    _answered(rdir, D900="2026-11-14T04:00:00+01:00")
    row = _rows(rdir, _decision(proof=_proof(state)))["D900"]
    assert row["proof"]["build the reader"]["predicate"] == "file_contains"
    assert (row["answered"], proofs.unproven(row)) == (True, unproven)


def test_a_decision_being_built_is_shown_only_with_a_proof_to_check(rdir):
    """The ledger's own resolution is its answer. Of the disposal words this is the one a proof opens:
    on a settled row it says that the work is done."""
    being_built = _decision("D1", status="in_progress", resolution=OPTIONS[0],
                            proof=_proof(proofs.IN_PROGRESS))
    rows = _rows(rdir, being_built, {**being_built, "id": "D2", "status": "settled"},
                 {**being_built, "id": "D3", "status": "shipped"})
    assert list(rows) == ["D1"]
    assert (rows["D1"]["answered"], rows["D1"]["answer"]) == (True, OPTIONS[0])
    assert proofs.unproven(rows["D1"]) is True


def test_the_rows_are_those_of_the_stream(rdir):
    """The list the Messages page shows, or the operator would be asked what no surface has. The report
    file holds another row here, and a routine may be in the middle of writing it."""
    seed_report(rdir, {"decisions": [_decision("D7")]})
    atomic_write_json(rdir / "audit" / "report.json", {"decisions": [_decision("D99")]})
    assert [row["qid"] for row in _read_decisions(rdir)] == ["audit:D7"]


def test_a_decision_without_a_proof_is_served_without_one(rdir):
    """None is invented, so history settled before there were proofs stays settled."""
    row = _rows(rdir, _decision())["D900"]
    assert "proof" not in row
    assert proofs.unproven({**row, "answered": True}) is False


@pytest.mark.parametrize("broken", [
    pytest.param({"build the reader": {"predicate": "x", "reads": "y"}}, id="no-category"),
    pytest.param({"build the reader": {"predicate": "x", "reads": "y", "category": "unclear"}},
                 id="an-unknown-category"),
    pytest.param({"build the reader": "a sentence about it"}, id="not-a-map"),
    pytest.param({"another option": {"predicate": "x", "reads": "y", "category": "routine_act"}},
                 id="an-option-not-offered"),
    pytest.param({opt: {k: v for k, v in entry.items() if k != "reads"}
                  for opt, entry in _proof().items()}, id="nothing-to-read"),
    pytest.param({}, id="empty")])
def test_a_malformed_proof_is_dropped_rather_than_served(rdir, broken):
    """The ledger is another routine's file, and a proof no predicate could ever clear would park the
    row for good. What is malformed is the engine's own module's to say."""
    assert not broken or proofs.problems(broken, OPTIONS)
    assert _valid_proof({"proof": broken}, OPTIONS) == {}
    assert "proof" not in _rows(rdir, _decision(proof=broken))["D900"]
