"""The sweep that checks an answered decision's proof against the world, and the predicate that asks
whether a proposed settings change is live."""

from __future__ import annotations

import pytest
import yaml

from rsched.core.paths import atomic_write_json, read_json
from rsched.messages import decline, proofcheck, proofs

RAISE, LEAVE = "a: raise it to 500", "b: leave it at 400"
PATCH = {"budgets": {"max_turns": 500}}


def _set_turns(routine_dir, turns: int) -> None:
    routine_dir.mkdir(exist_ok=True)
    cfg = {"budgets": {"max_turns": turns, "max_minutes": 240}, "schedule": {"cron": "0 7 * * *"}}
    (routine_dir / "routine.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")


def _answered(routine_dir, *, predicate: str = "config_patch_live", **fields):
    """A decision whose answer was RAISE, as the archive holds it. Returns the record's path."""
    proof = {option: {"predicate": predicate, "reads": "routine.yaml", "category": "operator_act"}
             for option in (RAISE, LEAVE)}
    path = routine_dir / "questions" / "answered" / "q-1.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, {"qid": "q-1", "question": "Raise it?", "options": [RAISE, LEAVE],
                             "answered": True, "answer": RAISE, "config_patch": PATCH,
                             "proof": proofs.answered(proofs.filed(proof), RAISE), **fields})
    return path


def _proof(path) -> dict:
    return read_json(path)["proof"][RAISE]


@pytest.mark.parametrize(("live", "state"), [(500, proofs.POSITIVE), (400, proofs.NEGATIVE)])
def test_a_change_is_proven_by_the_value_that_is_live(tmp_path, live, state):
    """Compared key by key: the config holds much more than the patch names. An act recorded and
    still not visible is NEGATIVE, never merely open."""
    _set_turns(tmp_path, live)
    path = _answered(tmp_path)
    assert proofcheck.sweep_routine(tmp_path) == 1
    assert _proof(path)["state"] == state
    assert proofs.unproven(read_json(path)) is (state == proofs.NEGATIVE)


def test_an_absent_proof_is_checked_again_and_a_found_one_is_not(tmp_path):
    """The change may be applied a day later, and a loud row that never clears is one a person
    learns to ignore."""
    _set_turns(tmp_path, 400)
    path = _answered(tmp_path)
    proofcheck.sweep_routine(tmp_path)
    _set_turns(tmp_path, 500)
    assert proofcheck.sweep_routine(tmp_path) == 1
    found = path.read_bytes()
    assert _proof(path)["state"] == proofs.POSITIVE
    assert proofcheck.sweep_routine(tmp_path) == 0
    assert path.read_bytes() == found


def test_a_check_nobody_built_is_recorded_as_the_routines_own_word(tmp_path):
    """D357, the operator: "Record an unknown predicate as self-attested, so it leaves the
    Unproven band". Nothing here can ever read that check, so `in_progress` said "the work has
    not landed yet" about a row for which it would never say anything else — 216 of the 227
    proofs on this instance named such a predicate."""
    _set_turns(tmp_path, 500)
    path = _answered(tmp_path, predicate="release_names_item")
    assert proofcheck.sweep_routine(tmp_path) == 1
    assert _proof(path)["state"] == proofs.SELF_ATTESTED
    assert proofs.unproven(read_json(path)) is False
    assert _proof(path)["checked_ts"]


def test_a_self_attested_proof_is_not_attested_again(tmp_path):
    """It is a terminal reading: nothing more can ever be learned about it, so a nightly sweep
    over an instance's whole history must not rewrite every such row for ever."""
    _set_turns(tmp_path, 500)
    path = _answered(tmp_path, predicate="release_names_item")
    proofcheck.sweep_routine(tmp_path)
    found = path.read_bytes()
    assert proofcheck.sweep_routine(tmp_path) == 0
    assert path.read_bytes() == found


def test_a_predicate_that_raises_still_leaves_the_state_alone(tmp_path, monkeypatch):
    """An exception is no verdict — the one case that must NOT become an attestation, because
    the check exists and might answer tomorrow."""
    def boom(record, *, rdir, routines_home):
        raise RuntimeError("the config would not parse")
    monkeypatch.setitem(proofcheck.PREDICATES, "config_patch_live", boom)
    _set_turns(tmp_path, 500)
    path = _answered(tmp_path)
    before = path.read_bytes()
    assert proofcheck.sweep_routine(tmp_path) == 0
    assert path.read_bytes() == before
    assert proofs.unproven(read_json(path)) is True


def test_a_row_archived_before_the_fix_is_healed_from_its_own_answer(tmp_path):
    """F1124: every archive row was written from the PENDING record, so all its options stayed
    `open` however the decision was answered — 227 rows on this instance, none of which the
    sweep could see as outstanding. The answer is on the record, so the selection is re-derived
    rather than migrated."""
    _set_turns(tmp_path, 500)
    proof = {option: {"predicate": "config_patch_live", "reads": "routine.yaml",
                      "category": "operator_act"} for option in (RAISE, LEAVE)}
    path = _answered(tmp_path, proof=proofs.filed(proof))
    assert [e["state"] for e in read_json(path)["proof"].values()] == [proofs.OPEN] * 2
    assert proofcheck.sweep_routine(tmp_path) == 1
    assert _proof(path)["state"] == proofs.POSITIVE
    assert read_json(path)["proof"][LEAVE]["state"] == proofs.DECLINED


def test_a_single_option_row_is_selected_by_having_been_answered_at_all(tmp_path):
    """One option is an ACKNOWLEDGEMENT, not a choice (`readmodels/decisions/ledger.py` rules the
    same), and the console's one-click apply writes a canned answer text that matches no option by
    name — 47 of the 69 rows this instance could not otherwise heal are exactly that shape."""
    _set_turns(tmp_path, 500)
    proof = {RAISE: {"predicate": "config_patch_live", "reads": "routine.yaml",
                     "category": "operator_act"}}
    path = _answered(tmp_path, proof=proofs.filed(proof), options=[RAISE],
                     answer="approved & applied the proposed config change")
    assert proofcheck.sweep_routine(tmp_path) == 1
    assert _proof(path)["state"] == proofs.POSITIVE


def test_a_declined_single_option_row_is_never_selected_by_its_refusal(tmp_path):
    """The operator said no, so nothing was carried out and nothing may read as carried out."""
    _set_turns(tmp_path, 500)
    proof = {RAISE: {"predicate": "config_patch_live", "reads": "routine.yaml",
                     "category": "operator_act"}}
    path = _answered(tmp_path, proof=proofs.filed(proof), options=[RAISE],
                     answer=decline.PHRASE, decision=decline.DECISION)
    before = path.read_bytes()
    assert proofcheck.sweep_routine(tmp_path) == 0
    assert path.read_bytes() == before


def test_an_old_row_whose_answer_names_no_option_is_left_alone(tmp_path):
    """Prose selects nothing, and a state nobody chose must never be written. A decision with
    SEVERAL options is never selected by the mere fact of an answer."""
    _set_turns(tmp_path, 500)
    proof = {option: {"predicate": "config_patch_live", "reads": "routine.yaml",
                      "category": "operator_act"} for option in (RAISE, LEAVE)}
    path = _answered(tmp_path, proof=proofs.filed(proof), answer="do whatever you think best")
    before = path.read_bytes()
    assert proofcheck.sweep_routine(tmp_path) == 0
    assert path.read_bytes() == before


@pytest.mark.parametrize("proof", [None, {}], ids=["never asked for one", "empty"])
def test_a_decision_with_no_proof_is_not_rewritten(tmp_path, proof):
    """Settled history keeps its bytes and its stamps."""
    path = _answered(tmp_path, proof=proof)
    before = path.read_bytes()
    assert proofcheck.sweep_routine(tmp_path) == 0
    assert path.read_bytes() == before


def test_a_change_to_another_routine_is_read_from_that_routines_config(tmp_path):
    """The asker's own would prove the wrong thing."""
    _set_turns(tmp_path / "asker", 400)
    _set_turns(tmp_path / "subject", 500)
    path = _answered(tmp_path / "asker", config_target="subject")
    assert proofcheck.sweep_routine(tmp_path / "asker", routines_home=tmp_path) == 1
    assert _proof(path)["state"] == proofs.POSITIVE


def test_a_page_can_tell_which_checks_exist(tmp_path):
    assert proofcheck.known("config_patch_live") and "config_patch_live" in proofcheck.PREDICATES
    assert proofcheck.known("something_nobody_built") is False
    with pytest.raises(KeyError):
        proofcheck.run_predicate("something_nobody_built", {}, routines_home=tmp_path)
