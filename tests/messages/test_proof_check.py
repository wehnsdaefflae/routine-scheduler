"""The sweep that checks an answered decision's proof against the world, and the predicate that asks
whether a proposed settings change is live."""

from __future__ import annotations

import pytest
import yaml

from rsched.core.paths import atomic_write_json, read_json
from rsched.messages import proofcheck, proofs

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


def test_a_check_nobody_built_leaves_the_decision_owed(tmp_path):
    """A check that cannot run must never read as one that failed."""
    _set_turns(tmp_path, 500)
    path = _answered(tmp_path, predicate="release_names_item")
    before = path.read_bytes()
    assert proofcheck.sweep_routine(tmp_path) == 0
    assert path.read_bytes() == before
    assert proofs.unproven(read_json(path)) is True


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
