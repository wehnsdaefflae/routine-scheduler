"""A decision's proof: per option, what would show that its answer was carried out. Recording the
answer does not settle such a decision; a positive proof does."""

from __future__ import annotations

import pytest

from decision_builders import pending_question
from rsched.core.paths import read_json
from rsched.messages import answerfile, proofs, questions

SHIP, LEAVE = "a: ship it", "b: leave it"
PROOF = {
    SHIP: {"predicate": "release_names_item", "reads": "state/shipped.jsonl",
           "category": "routine_act"},
    LEAVE: {"predicate": "item_row_dropped", "reads": "audit/report.json",
            "category": "routine_act"},
}


def _states(proof: dict) -> dict[str, str]:
    return {option: entry["state"] for option, entry in proof.items()}


@pytest.mark.parametrize(("spec", "names"), [
    (PROOF, []),
    ({**PROOF, SHIP: {"predicate": "release_names_item"}}, [SHIP, "reads", "category"]),
    ({SHIP: PROOF[SHIP]}, [LEAVE]),
    ({**PROOF, SHIP: {**PROOF[SHIP], "category": "whatever"}}, [SHIP, "whatever"]),
    ({**PROOF, "c: typo": PROOF[SHIP]}, ["c: typo"]),
])
def test_every_option_needs_a_whole_proof_at_filing(spec, names):
    """Invented after the answer, a proof proves whatever its author now wishes had been promised.
    One complaint names the option and everything it lacks."""
    found = proofs.problems(spec, list(PROOF))
    assert len(found) == bool(names)
    assert all(name in found[0] for name in names)


def test_a_decision_is_filed_with_every_option_open(tmp_path):
    record = read_json(questions.file_question(tmp_path, "q-1", "Ship it?", list(PROOF),
                                               "20261108-140001", proof=PROOF))
    assert _states(record["proof"]) == {SHIP: proofs.OPEN, LEAVE: proofs.OPEN}
    assert {k: v for k, v in record["proof"][SHIP].items() if k != "state"} == PROOF[SHIP]


@pytest.mark.parametrize(("choice", "states", "told"), [
    (SHIP, {SHIP: proofs.IN_PROGRESS, LEAVE: proofs.DECLINED}, True),
    ("whichever is cheaper", {SHIP: proofs.OPEN, LEAVE: proofs.OPEN}, False),
])
def test_an_answer_moves_the_chosen_option_on_and_settles_nothing(tmp_path, choice, states, told):
    """Prose selects no option, and is not unanswered either. The run that asked learns that a
    chosen answer is conditional, and on what: one that reads a yes as done plans on work nobody
    has shown."""
    pending_question(tmp_path, "q-1", options=list(PROOF), proof=proofs.filed(PROOF))
    answerfile.write(tmp_path, "q-1", {"text": choice})
    (pair,) = questions.collect_deferred_answers(tmp_path, tmp_path / "consumed")
    assert _states(pair["proof"]) == states
    assert proofs.unproven({"answered": True, "proof": pair["proof"]}) is True
    said = questions.verdict_lines(pair)
    assert bool(said) is told
    if told:
        assert "CONDITIONAL" in said
        assert all(PROOF[choice][field] in said for field in ("predicate", "reads"))


@pytest.mark.parametrize(("found", "state", "unproven"), [
    (True, proofs.POSITIVE, False), (False, proofs.NEGATIVE, True)])
def test_only_a_proof_that_was_found_settles_the_decision(found, state, unproven):
    """Checked and absent is the case nobody expects: the run is told to say what happened."""
    proof = proofs.checked(proofs.answered(proofs.filed(PROOF), SHIP), SHIP, found=found)
    record = {"answered": True, "proof": proof}
    assert proofs.state_of(record) == state
    assert proofs.unproven(record) is unproven
    assert ("came back ABSENT" in proofs.digest_line(record)) is unproven


def test_a_page_shows_the_state_that_matters_most():
    """An absent proof is louder than an open option, and one found clears the row whatever the
    others say."""
    proof = proofs.filed(PROOF)
    seen = [proofs.state_of({"proof": proof})]
    for option, found in ((SHIP, False), (LEAVE, True)):
        proof = proofs.checked(proof, option, found=found)
        seen.append(proofs.state_of({"proof": proof}))
    assert seen == [proofs.OPEN, proofs.NEGATIVE, proofs.POSITIVE]


def test_an_attested_option_clears_the_row_without_claiming_a_check_ran():
    """D357: nothing here can read that predicate, so the routine's own word is all the record
    can ever hold — less than proof, and more than a promise still owed."""
    proof = proofs.attested(proofs.answered(proofs.filed(PROOF), SHIP), SHIP)
    record = {"answered": True, "proof": proof}
    assert proofs.state_of(record) == proofs.SELF_ATTESTED
    assert proofs.unproven(record) is False
    assert proof[SHIP]["checked_ts"] and proof[LEAVE]["state"] == proofs.DECLINED
    assert proofs.SELF_ATTESTED not in proofs.UNPROVEN_STATES


def test_an_attestation_never_quiets_a_sibling_whose_check_came_back_absent():
    """The one alarm about a decision already made must outrank a state that read nothing."""
    proof = proofs.checked(proofs.answered(proofs.filed(PROOF), SHIP), SHIP, found=False)
    assert proofs.state_of({"proof": proofs.attested(proof, LEAVE)}) == proofs.NEGATIVE


def test_an_option_the_decision_never_offered_cannot_be_attested():
    with pytest.raises(KeyError):
        proofs.attested(proofs.filed(PROOF), "an option nobody offered")


def test_a_decision_with_no_proof_is_settled_by_its_answer(tmp_path):
    """The key is absent, not empty, and nothing is said about it."""
    record = read_json(questions.file_question(tmp_path, "q-1", "Ship it?", ["yes"], "20261108"))
    assert "proof" not in record
    for settled in ({**record, "answered": True}, {"answered": True, "proof": {}}):
        assert proofs.unproven(settled) is False
        assert proofs.state_of(settled) == proofs.digest_line(settled) == ""
    assert proofs.unproven({"proof": proofs.filed(PROOF)}) is False   # and nobody answered this


def test_an_option_never_offered_cannot_be_checked():
    """A typo would write a state nobody asked for onto a record that then looks proven."""
    with pytest.raises(KeyError, match="offers no option"):
        proofs.checked(proofs.filed(PROOF), "c: something else", found=True)
