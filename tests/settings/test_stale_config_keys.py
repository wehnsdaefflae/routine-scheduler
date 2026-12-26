"""A stored key the vocabulary no longer has is cleared by the next save, which names it. The same key
sent in a save is a typo, and is refused."""

from __future__ import annotations

import pytest
import yaml
from fastapi import HTTPException

from helpers import routine_yaml
from rsched.config import load_routine, load_tuning, write_tuning
from rsched.config.base import LADDER_KEYS, TUNING_KEYS
from rsched.core.paths import read_yaml
from rsched.settings.patch_merge import apply_ladder, apply_run_gate

LADDER = {"enabled": True, "max_depth": 3, "rung_height": 3}
TUNING = {"ladder_rung_height": 50, "ladder_turn_interval": 50}


@pytest.mark.parametrize(("apply", "field", "stored", "patch", "saved", "repaired"), [
    (apply_ladder, "ladder", LADDER, {"rung_height": 5}, {"enabled": True, "rung_height": 5},
     ["ladder.max_depth"]),
    # nothing but the stale key: the rest is read over the defaults, as the loader reads it
    (apply_ladder, "ladder", {"max_depth": 9}, {"enabled": True},
     {"enabled": True, "rung_height": 3}, ["ladder.max_depth"]),
    (apply_run_gate, "run_gate",
     {"enabled": False, "timeout_s": 30, "checks": [], "poll_s": 5}, {"timeout_s": 60},
     {"enabled": False, "timeout_s": 60, "checks": []}, ["run_gate.poll_s"]),
])
def test_a_save_clears_a_stale_stored_key_and_names_it(
        apply, field, stored, patch, saved, repaired):
    """Written back untouched, the loader would report it for ever; judged with the patch, every
    save of that block would be refused."""
    raw = {field: dict(stored)}
    assert apply(raw, {field: patch}) == repaired
    assert {k: raw[field][k] for k in saved} == saved
    assert repaired[0].split(".")[1] not in raw[field]
    if field == "ladder":
        assert set(raw[field]) == set(LADDER_KEYS)


@pytest.mark.parametrize(("apply", "raw", "updates"), [
    (apply_ladder, {"ladder": dict(LADDER)}, {"ladder": {"max_depth": 3}}),
    (apply_ladder, {"ladder": dict(LADDER)}, {"ladder": {"bogus": 1}}),
    (apply_run_gate, {}, {"run_gate": {"timeuot_s": 60}}),
])
def test_an_unknown_key_in_the_save_itself_is_refused(apply, raw, updates):
    """Dropped in silence, the save would report success and do nothing."""
    with pytest.raises(HTTPException) as refused:
        apply(raw, updates)
    assert refused.value.status_code == 400 and "unknown key" in str(refused.value.detail)


def test_the_tuning_file_is_cleared_the_same_way(tmp_path):
    """Whoever writes it, a run included. What the writer keeps is what the loader reads."""
    (tmp_path / "tuning.yaml").write_text(yaml.safe_dump(TUNING), encoding="utf-8")
    assert write_tuning(tmp_path, {"ladder_turn_interval": 60}) == ["ladder_rung_height"]
    assert load_tuning(tmp_path) == ({"ladder_turn_interval": 60}, [])
    write_tuning(tmp_path, {k: 9 for k in TUNING_KEYS if k != "deliberation"})
    assert set(read_yaml(tmp_path / "tuning.yaml")) <= set(TUNING_KEYS)


def test_one_save_from_the_page_repairs_both_files_and_says_what_it_cleared(
        api_client, make_routine):
    client, _ = api_client
    d = make_routine(slug="stale")
    (d / "routine.yaml").write_text(yaml.safe_dump({**routine_yaml(d), "ladder": LADDER}),
                                    encoding="utf-8")
    (d / "tuning.yaml").write_text(yaml.safe_dump(TUNING), encoding="utf-8")
    assert sorted(load_routine(d)[1]) == [
        "ladder.max_depth: unknown ladder key (expected one of ['enabled', 'rung_height'])",
        "tuning.yaml ladder_rung_height: unknown tuning key"]
    answer = client.patch("/api/routines/stale", json={
        "ladder": {"enabled": True, "rung_height": 2}, "ladder_turn_interval": 60})
    assert answer.status_code == 200, answer.text
    assert sorted(answer.json()["repaired"]) == ["ladder.max_depth", "tuning.ladder_rung_height"]
    cfg, problems = load_routine(d)
    assert problems == [] and cfg.ladder == {"enabled": True, "rung_height": 2}
    assert load_tuning(d) == ({"ladder_turn_interval": 60}, [])
    # nothing left to clear, so nothing is said
    answer = client.patch("/api/routines/stale", json={"ladder": {"enabled": False}})
    assert answer.status_code == 200 and "repaired" not in answer.json()


def test_a_save_of_tuning_alone_says_what_it_cleared_too(api_client, make_routine):
    """It never rewrites routine.yaml, and answers by a way out of its own."""
    client, _ = api_client
    d = make_routine(slug="tuned")
    (d / "tuning.yaml").write_text(yaml.safe_dump(TUNING), encoding="utf-8")
    answer = client.patch("/api/routines/tuned", json={"ladder_turn_interval": 60})
    assert answer.status_code == 200, answer.text
    assert answer.json()["repaired"] == ["tuning.ladder_rung_height"]
    assert load_tuning(d) == ({"ladder_turn_interval": 60}, [])
