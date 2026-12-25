"""A `models:` PATCH REPLACES the map wholesale, so re-sending it without one key CLEARS that
role silently — the loss the only shipped detector (`config/routine.py`'s orphan-effort
check) saw only when a vestigial `efforts.<role>` key happened to survive the same edit; this
pins the `model_role_cleared` row the patch writer now files per dropped role, that the clear
still SUCCEEDS (clearing a role must stay expressible), that a refused payload files nothing,
and that the name is in `health.vocab.EVENTS` beside the fire and lane families."""

from __future__ import annotations

import yaml

from helpers import health_events
from rsched.health import vocab
from rsched.settings.patch_merge import cleared_roles

LANE_EVENTS = ("lane_chain_done", "lane_chain_stopped", "lane_chain_member_skipped",
               "lane_fire_refused", "lane_fire_paused", "lane_fire_missed")
FIRE_EVENTS = ("fire_refused", "fire_paused", "fire_missed", "oneshot_skipped",
               "fire_gate_failed")


def _store_models(routines, slug: str, models: dict) -> None:
    """Put `models` in the routine's stored config — the map a later PATCH replaces."""
    path = routines / slug / "routine.yaml"
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    cfg["models"] = models
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")


# ---- the comparison ------------------------------------------------------------------------

def test_cleared_roles_names_a_dropped_role_and_its_model():
    stored = {"main": "m", "uncensored": "m"}
    assert cleared_roles(stored, {"main": "m"}) == [("uncensored", "m")]
    assert cleared_roles(stored, {"main": "m", "uncensored": ""}) == [("uncensored", "m")]
    assert cleared_roles(stored, {}) == [("main", "m"), ("uncensored", "m")]


def test_cleared_roles_is_silent_when_nothing_is_lost():
    stored = {"main": "m", "uncensored": "m"}
    assert cleared_roles(stored, stored) == []
    assert cleared_roles(stored, {"main": "other", "uncensored": "m"}) == []   # swapped, not lost
    assert cleared_roles({}, {"main": "m"}) == []
    assert cleared_roles(None, None) == []


# ---- the row the patch writer files --------------------------------------------------------

def test_a_patch_that_drops_a_role_files_the_event_and_still_clears_it(api_client, make_routine):
    """The whole point: the clear SUCCEEDS — that is what makes "clear a role" expressible — and
    the health stream now says which role was lost and what it held."""
    c, tmp = make_routine_client(api_client, make_routine)
    _store_models(tmp / "routines", "testr", {"main": "m", "uncensored": "m"})

    r = c.patch("/api/routines/testr", json={"models": {"main": "m"}})
    assert r.status_code == 200, r.text

    raw = yaml.safe_load((tmp / "routines" / "testr" / "routine.yaml").read_text())
    assert raw["models"] == {"main": "m"}          # behaviour unchanged: the role is cleared
    (row,) = health_events(tmp / "routines", event="model_role_cleared")
    assert row["routine"] == "testr"
    assert row["run_id"] == ""                     # a console edit happens in the daemon
    assert (row["role"], row["model"]) == ("uncensored", "m")
    assert "uncensored" in row["detail"]


def test_two_roles_dropped_in_one_edit_are_two_rows(api_client, make_routine):
    c, tmp = make_routine_client(api_client, make_routine)
    _store_models(tmp / "routines", "testr",
                  {"main": "m", "tool_call": "m", "uncensored": "m"})

    assert c.patch("/api/routines/testr", json={"models": {"main": "m"}}).status_code == 200
    rows = health_events(tmp / "routines", event="model_role_cleared")
    assert [r["role"] for r in rows] == ["tool_call", "uncensored"]


def test_a_patch_refused_over_another_field_files_nothing(api_client, make_routine):
    """All or nothing covers the event too: a patch whose LATER field is refused cleared no role,
    so a row saying it did would send its reader after a loss that never happened."""
    c, tmp = make_routine_client(api_client, make_routine)
    _store_models(tmp / "routines", "testr", {"main": "m", "uncensored": "m"})

    r = c.patch("/api/routines/testr", json={"models": {"main": "m"}, "pattern": "no-such"})
    assert r.status_code == 400
    raw = yaml.safe_load((tmp / "routines" / "testr" / "routine.yaml").read_text())
    assert raw["models"] == {"main": "m", "uncensored": "m"}
    assert health_events(tmp / "routines", event="model_role_cleared") == []


def test_an_edit_that_keeps_every_role_files_nothing(api_client, make_routine):
    c, tmp = make_routine_client(api_client, make_routine)
    _store_models(tmp / "routines", "testr", {"main": "m", "uncensored": "m"})

    ok = c.patch("/api/routines/testr", json={"models": {"main": "m", "uncensored": "m"}})
    assert ok.status_code == 200
    assert health_events(tmp / "routines", event="model_role_cleared") == []


def test_a_refused_models_payload_clears_nothing_and_files_nothing(api_client, make_routine):
    """Filed AFTER validation: a 400 wrote nothing to the file, so it lost no role either."""
    c, tmp = make_routine_client(api_client, make_routine)
    _store_models(tmp / "routines", "testr", {"main": "m", "uncensored": "m"})

    bad = c.patch("/api/routines/testr", json={"models": {"main": "no-such-model"}})
    assert bad.status_code == 400
    raw = yaml.safe_load((tmp / "routines" / "testr" / "routine.yaml").read_text())
    assert raw["models"] == {"main": "m", "uncensored": "m"}
    assert health_events(tmp / "routines", event="model_role_cleared") == []


def make_routine_client(api_client, make_routine):
    """(client, tmp_path) with the shared test routine on disk — every case patches its models."""
    make_routine(slug="testr")
    return api_client


# ---- the vocabulary ------------------------------------------------------------------------

def test_the_event_is_registered_and_documented():
    """Every reader filters on `health.vocab.EVENTS`, and an entry nobody can read the meaning
    of is read by nobody — `tests/health/test_health_events.py` checks the first half fleet-wide."""
    assert "model_role_cleared" in vocab.EVENTS
    assert vocab.EVENTS["model_role_cleared"].doc.strip()
    assert "role" in vocab.EVENTS["model_role_cleared"].fields


def test_the_vocabulary_holds_every_lane_name():
    """The LANE family is written through an f-string and by two other modules, so its names
    reach the one list every reader filters on only by being spelled there."""
    for name in LANE_EVENTS:
        assert name in vocab.EVENTS, name
        assert vocab.EVENTS[name].doc.strip(), name


def test_the_vocabulary_holds_every_fire_name():
    """What became of a due fire is decided before any run exists, so nothing but this list
    tells a reader those names can arrive — `fire_gate_failed` the newest of them."""
    for name in FIRE_EVENTS:
        assert name in vocab.EVENTS, name
        assert vocab.EVENTS[name].doc.strip(), name


def test_a_routines_fire_and_a_lanes_are_documented_apart():
    """`fire_paused` is a ROUTINE's own fire and `lane_fire_paused` a lane's: two entries, each
    saying what its own `routine` field holds, never one paragraph for the pair."""
    assert "slug" in vocab.EVENTS["fire_paused"].doc
    assert "lane id" in vocab.EVENTS["lane_fire_paused"].doc
