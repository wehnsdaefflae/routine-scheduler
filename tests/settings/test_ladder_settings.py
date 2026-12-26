"""The escalation ladder's settings: whether a run is watched is the user's configuration, how often a
rung fires is tuning, and a save that would switch it off by accident is refused."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from helpers import bare_routine
from rsched.config import load_routine, load_tuning, write_tuning
from rsched.config.base import DEFAULT_TURN_INTERVAL, MIN_OVERSIGHT_TURNS, TUNING_KEYS
from rsched.core.paths import read_yaml
from rsched.engine.oversight.ladder import ladder_settings, oversight_turns_for
from rsched.settings import fields
from rsched.settings.patch_merge import apply_ladder, validate_tuning
from rsched.settings.patchmodels import RoutinePatch


@pytest.fixture
def d(tmp_path):
    return bare_routine(tmp_path, "alpha")


def _shown(routine_dir) -> dict:
    """What the settings page reads."""
    cfg, _ = load_routine(routine_dir)
    return fields.snapshot(cfg)


def test_being_watched_is_config_and_the_pace_is_tuning():
    """A run may tune its own pace, never whether it is watched. A setting no vocabulary holds
    cannot be shown on the page at all, and one the patch model lacks is dropped from a save that
    reports success."""
    assert {"deliberation", "ladder_turn_interval", "oversight_turns"} == set(TUNING_KEYS)
    assert set(TUNING_KEYS) <= set(RoutinePatch.model_fields)
    assert {"ladder", *TUNING_KEYS} <= set(fields.BY_KEY)
    assert (fields.BY_KEY["ladder"].group, fields.BY_KEY["ladder_turn_interval"].group) == (
        "limits", "models")


def test_the_patch_route_saves_every_tuning_key_to_the_tuning_file(api_client, make_routine):
    """One the route did not know would fall through to routine.yaml, where nothing reads it."""
    client, _ = api_client
    d = make_routine(slug="tuned")
    sent = {"deliberation": "terse", "ladder_turn_interval": 30, "oversight_turns": 12}
    assert set(sent) == set(TUNING_KEYS)
    before = (d / "routine.yaml").read_bytes()
    answer = client.patch("/api/routines/tuned", json=sent)
    assert answer.status_code == 200, answer.text
    assert set(answer.json()["updated"]) == set(TUNING_KEYS)
    assert read_yaml(d / "tuning.yaml") == sent
    assert (d / "routine.yaml").read_bytes() == before


def test_an_unknown_ladder_key_is_named_and_not_obeyed(d):
    """A ladder running to a depth no page can show would be watched by nobody who knew."""
    (d / "routine.yaml").write_text("slug: alpha\nladder:\n  enabled: true\n  max_depth: 9\n",
                                    encoding="utf-8")
    cfg, problems = load_routine(d)
    assert any("unknown ladder key" in p and "max_depth" in p for p in problems)
    assert cfg.ladder == fields.snapshot(cfg)["ladder"] == {"enabled": True, "rung_height": 3}


def test_the_page_shows_the_defaults_a_routine_never_mentioned(d):
    shown = _shown(d)
    assert shown["ladder"] == {"enabled": False, "rung_height": 3}
    assert shown["ladder_turn_interval"] == DEFAULT_TURN_INTERVAL == 50
    assert shown["oversight_turns"] is None


def test_a_derived_rung_budget_is_another_setting_than_the_same_number_pinned(d):
    """Only the derived one follows when the interval changes. Taking the pin away derives it
    again and leaves the rest of the tuning alone."""
    derived = oversight_turns_for(DEFAULT_TURN_INTERVAL)
    assert not fields.equal("oversight_turns", None, derived)
    write_tuning(d, {"oversight_turns": derived, "ladder_turn_interval": 30,
                     "deliberation": "terse"})
    assert _shown(d)["oversight_turns"] == derived
    write_tuning(d, {"oversight_turns": None})
    assert load_tuning(d) == ({"ladder_turn_interval": 30, "deliberation": "terse"}, [])
    cfg, _ = load_routine(d)
    assert fields.snapshot(cfg)["oversight_turns"] is None
    watched = ladder_settings(SimpleNamespace(routine=cfg))
    assert (watched["turn_interval"], watched["rung_height"], watched["oversight_turns"]) == (
        30, 3, oversight_turns_for(30))


@pytest.mark.parametrize(("stored", "patch", "saved"), [
    ({"enabled": True, "rung_height": 3}, {"rung_height": 5}, {"enabled": True, "rung_height": 5}),
    (None, {"enabled": True}, {"enabled": True, "rung_height": 3}),
])
def test_a_part_of_the_ladder_is_saved_over_what_is_stored(stored, patch, saved):
    raw = {"ladder": stored} if stored else {}
    assert apply_ladder(raw, {"ladder": patch}) == []
    assert raw["ladder"] == saved


@pytest.mark.parametrize("patch", [
    {"rung_height": 0}, {"rung_height": -1}, {"rung_height": True}, {"enabled": "yes"},
    {"bogus": 1}, {"max_depth": 3},
])
def test_a_bad_ladder_value_is_refused_rather_than_degraded(patch):
    """The loader reads what it cannot use as off, which is safe there. A save that did the same
    would report success and stop the watching."""
    with pytest.raises(HTTPException) as refused:
        apply_ladder({}, {"ladder": patch})
    assert refused.value.status_code == 400 and "ladder" in str(refused.value.detail)


@pytest.mark.parametrize(("tuning", "sound"), [
    ({"ladder_turn_interval": DEFAULT_TURN_INTERVAL}, True),
    ({"oversight_turns": MIN_OVERSIGHT_TURNS}, True),
    ({"oversight_turns": 0}, True),               # derive it again
    ({"deliberation": "terse"}, True),
    ({"ladder_turn_interval": MIN_OVERSIGHT_TURNS - 1}, False),
    ({"ladder_turn_interval": 0}, False),         # no interval to derive a budget from
    ({"oversight_turns": MIN_OVERSIGHT_TURNS - 1}, False),
    ({"oversight_turns": True}, False),
    ({"deliberation": "nonsense"}, False),
])
def test_tuning_is_held_to_the_engines_own_floors(tuning, sound):
    if sound:
        validate_tuning(tuning)
        return
    with pytest.raises(HTTPException) as refused:
        validate_tuning(tuning)
    assert refused.value.status_code == 400 and next(iter(tuning)) in str(refused.value.detail)
