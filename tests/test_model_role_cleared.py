"""A `models:` PATCH REPLACES the map wholesale, so re-sending it without one key CLEARS that
role silently — the loss the only shipped detector (`config/routine_scrub.py`'s orphan-effort
check) saw only when a vestigial `efforts.<role>` key happened to survive the same edit; this
pins the `model_role_cleared` row the patch writer now files per dropped role, that the clear
still SUCCEEDS (clearing a role must stay expressible), that a refused payload files nothing,
and the vocabulary split the new name was paid for with — the LANE family moved to
`health_vocab_lanes.py` and is joined back, so `health_vocab.EVENTS` still holds every name."""

from __future__ import annotations

import yaml

from helpers import health_events
from rsched.health import health_vocab, health_vocab_fires, health_vocab_lanes
from rsched.settings.patch_bindings import cleared_roles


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


# ---- the vocabulary, and the split that made room for the name -----------------------------

def test_the_event_is_registered_and_documented():
    """Every reader filters on `health_vocab.EVENTS`, and an entry nobody can read the meaning
    of is read by nobody — `tests/test_health_events.py` checks the first half fleet-wide."""
    assert "model_role_cleared" in health_vocab.EVENTS
    assert "model_role_cleared:" in (health_vocab.__doc__ or "")
    assert "role" in (health_vocab.__doc__ or "")


def test_the_joined_vocabulary_still_holds_every_lane_name():
    """The split's own guard: the LANE family lives in its own module now, and a join that
    dropped it would take five documented names out of the one list every reader filters on —
    invisibly, because nothing else imports them."""
    assert health_vocab_lanes.EVENTS
    for name in health_vocab_lanes.EVENTS:
        assert name in health_vocab.EVENTS, name
    assert len(set(health_vocab.EVENTS)) == len(health_vocab.EVENTS), "a name is joined twice"


def test_the_joined_vocabulary_still_holds_every_fire_name():
    """The FIRE family's own guard: what became of a due fire is documented in its own module,
    and its newest name `fire_gate_failed` reaches the one list every reader filters on only
    through the join — a dropped unpack would take five names out of it invisibly."""
    fires_doc = health_vocab_fires.__doc__ or ""
    assert health_vocab_fires.EVENTS
    for name in health_vocab_fires.EVENTS:
        assert name in health_vocab.EVENTS, name
        # `oneshot_skipped` is explained inside `fire_paused`'s paragraph — one rule stated
        # once for a routine's fire and a one-shot — so the prose is what must be in the
        # module, not a heading of its own.
        assert name in fires_doc, name
        assert f"{name}:" not in (health_vocab.__doc__ or ""), f"{name} documented twice"
    assert "fire_gate_failed:" in fires_doc


def test_the_moved_paragraphs_moved_with_their_names():
    """A name whose prose stayed behind, or prose whose name left, is the half-split that makes
    the vocabulary unreadable: each lane name is documented in the module that exports it, and
    `fire_paused` — a routine's own fire, not a lane's — stayed in the main vocabulary."""
    lanes_doc = health_vocab_lanes.__doc__ or ""
    main_doc = health_vocab.__doc__ or ""
    for name in health_vocab_lanes.EVENTS:
        assert f"{name}:" in lanes_doc or f"{name} /" in lanes_doc, name
        assert f"{name}:" not in main_doc, f"{name} is documented in two places"
    # `fire_paused` — a ROUTINE's own fire, not a lane's — is documented apart from
    # `lane_fire_paused`, and since the FIRE family split it lives in its own module. What this
    # pins is the separation, not which file: the pair must never be documented together.
    assert "fire_paused:" in (health_vocab_fires.__doc__ or "")
    assert "fire_paused" in health_vocab.EVENTS
