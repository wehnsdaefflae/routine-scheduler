"""Mid-run config changes as in-flow messages (F337)."""

from __future__ import annotations

import pytest

from helpers import run_context, server_config
from rsched.settings import configflow
from rsched.settings.patchmodels import ConversationPatch, RoutinePatch


def test_every_patch_field_declares_its_half():
    """THE point of the module. A field the table does not know is a field whose live behaviour
    nobody decided — which is exactly how the drift happened the first time."""
    declared = set(configflow.CLASSIFICATION)
    for model in (RoutinePatch, ConversationPatch):
        missing = sorted(set(model.model_fields) - declared)
        assert not missing, (
            f"{model.__name__} has undeclared config field(s) {missing} — add each to "
            "configflow.CLASSIFICATION as LIVE (the engine adopts it at a turn boundary) or "
            "NEXT_RUN, with the reason the run is shown")


#: The authority fields a mid-run ACCESS REQUEST reaches even though a config EDIT does not:
#: `grantoverlay._seed` folds the decided entity into `ctx.granted_now` and `rebuild_policy`
#: re-projects the action schema, so the grant is usable on the next turn — including
#: `allow_forever`, which the web layer additionally writes to the config.
GRANTABLE_MID_RUN = ("permissions", "capabilities", "machines", "fs_read_roots",
                     "fs_write_roots")


@pytest.mark.parametrize("field", GRANTABLE_MID_RUN)
def test_an_authority_fields_reason_says_a_mid_run_request_still_reaches_the_run(field):
    """R3380: a run was told three contradictory things in two turns — the refusal said the
    refusal was "permanent for this run", the grant answer said "allowed permanently … usable
    now", and the config-patch ENGINE NOTE in the SAME observation said it "takes effect at your
    NEXT RUN". The send then worked immediately, so the note was what misled: it is right about a
    config EDIT and was read as a statement about the GRANT. Three of these five fields already
    carved the request out in their reason; `permissions` and `capabilities` did not, which is
    the pair the reporter hit. The half stays NEXT_RUN — a config edit really does wait — so what
    a test can hold is that the reason a run READS names the live route."""
    half, why = configflow.CLASSIFICATION[field]
    assert half == configflow.NEXT_RUN, f"{field} is no longer next-run; revisit this pin"
    low = why.lower()
    assert "request" in low, (
        f"{field}'s reason must tell the run that an access REQUEST decided mid-run reaches it, "
        f"so the note cannot be read as contradicting a grant answer — got: {why}")
    assert "config edit" in low or "config patch" in low, (
        f"{field}'s reason must name what actually waits (the config edit), not just what "
        f"arrives — got: {why}")


def test_each_surface_vocabulary_is_exactly_its_patch_model():
    """`engine/asks/protocol.py` judges a filed `config_patch` in the vocabulary of the surface its
    apply will PATCH. `configflow` reads each set off a request model, so what can still drift is
    the ROUTE: one typed with another model would refuse (or take) fields the filing check does
    not know about. Each route's own body annotation is therefore what the set is held to."""
    from typing import get_type_hints

    from rsched.web.conversations.api_conversation_config import patch_conversation
    from rsched.web.routines.api_routine_patch import patch_routine

    routine_body = get_type_hints(patch_routine)["patch"]
    conversation_body = get_type_hints(patch_conversation)["patch"]
    assert set(routine_body.model_fields) == configflow.ROUTINE_PATCH_FIELDS
    assert set(conversation_body.model_fields) == configflow.CONVERSATION_PATCH_FIELDS


def test_the_server_vocabulary_is_exactly_its_patch_model():
    """The THIRD surface (the instance's own config.yaml, 2026-10-19). Same pin as the two
    above: `settings/config_bridge.server_shape` refuses a stray key at filing time against
    `configflow.SERVER_PATCH_FIELDS`, and `PATCH /api/settings/server` accepts
    `ServerPatch` — a drift between them is either a refusal of a field that works or a
    decision card wearing a button that 422s."""
    from rsched.web.settings.serverpatch import ServerPatch

    assert set(ServerPatch.model_fields) == configflow.SERVER_PATCH_FIELDS


def test_every_server_patch_field_is_a_real_server_config_field():
    """A patchable field that `ServerConfig` does not have would be written to config.yaml and
    then reported as an unknown key by the loader — saved, ignored, and nobody told."""
    from rsched.config import ServerConfig

    stray = sorted(configflow.SERVER_PATCH_FIELDS - set(ServerConfig.model_fields))
    assert not stray, f"not ServerConfig fields: {stray}"


def test_the_server_surface_seals_the_authority_fields_by_omission():
    """The allow-list is FAIL-CLOSED, and this is the claim that makes it a boundary: the auth
    tokens, the bind address, the homes and the credential-carrying CATALOGS are patchable only
    if someone adds them here deliberately. A `ServerConfig` field added tomorrow is sealed on
    the day it lands, because the set names fields rather than excluding them."""
    for sealed in ("token", "routine_token", "bind", "port", "routines_home", "libraries_home",
                   "source_repo", "endpoints", "models", "machines", "decision_endpoints",
                   "decision_models"):
        assert sealed not in configflow.SERVER_PATCH_FIELDS, sealed


def test_the_model_row_vocabulary_is_exactly_its_patch_model():
    """The FOURTH surface (one row of the model catalog). Same pin as the three above: the
    filing check refuses a stray key against `configflow.MODEL_ROW_PATCH_FIELDS` and
    `PATCH /api/settings/models/{name}/row` accepts `ModelRowPatch`, so a drift between them
    is either a refusal of a field that works or a card wearing a button that 422s."""
    from rsched.web.settings.modelrow import ModelRowPatch

    assert set(ModelRowPatch.model_fields) == configflow.MODEL_ROW_PATCH_FIELDS


def test_every_model_row_field_is_a_real_model_config_field():
    """A proposable field `ModelConfig` does not have would be written into the catalog row and
    then reported as an unknown key by the loader — saved, ignored, and nobody told."""
    from rsched.config import ModelConfig

    stray = sorted(configflow.MODEL_ROW_PATCH_FIELDS - set(ModelConfig.model_fields))
    assert not stray, f"not ModelConfig fields: {stray}"


def test_the_model_row_surface_seals_identity_routing_and_the_whole_endpoint_catalog():
    """What the operator's narrow bridge deliberately leaves out, and why each is out: `name`
    and `model` IDENTIFY the row, `fallbacks` is a routing chain, and an ENDPOINT row is where
    the key material lives — the one property that justified sealing the catalogs at all."""
    for sealed in ("name", "model", "fallbacks", "api_key", "key_var", "key_env_file", "note"):
        assert sealed not in configflow.MODEL_ROW_PATCH_FIELDS, sealed
    # and the server surface still seals the catalog BLOCK, so no route writes it wholesale
    assert "models" not in configflow.SERVER_PATCH_FIELDS


def test_every_classification_names_a_half_and_a_reason():
    for field, (half, why) in configflow.CLASSIFICATION.items():
        assert half in (configflow.LIVE, configflow.NEXT_RUN), field
        # the reason is not decoration — the operator reads it in the message
        assert why and len(why) > 20, f"{field}: give a real reason, not {why!r}"


def test_classify_splits_the_two_halves_and_flags_the_undeclared():
    live, later, unknown = configflow.classify(
        ["budgets", "models", "deliberation", "schedule", "invented"])
    assert live == ["budgets", "deliberation"]
    assert later == ["models", "schedule"]
    # an undeclared field reads as UNKNOWN, never silently as next-run — that swallow is the
    # failure mode in miniature
    assert unknown == ["invented"]


def test_change_note_names_both_halves_with_reasons():
    note = configflow.change_note(
        ["budgets", "models"], {"budgets": {"max_turns": 80}, "models": {"main": "gpt"}})
    assert "IN EFFECT NOW" in note and "NEXT RUN" in note
    assert "budgets" in note.split("NEXT RUN")[0]        # the live half, first
    assert "models" in note.split("NEXT RUN")[1]
    assert "{'max_turns': 80}" in note                   # the actual new value, not just a name
    assert "re-derived from the new ceilings" in note    # ...and why it is in that half


def test_change_note_is_empty_when_nothing_changed():
    assert configflow.change_note([], {}) == ""


def test_change_note_says_so_for_an_undeclared_field():
    note = configflow.change_note(["invented"], {})
    assert "not classified" in note and "invented" in note


def test_adoptable_is_exactly_the_live_half():
    assert set(configflow.ADOPTABLE) == {
        f for f, (half, _) in configflow.CLASSIFICATION.items() if half == configflow.LIVE}


# ---- the engine half: what a live run actually does with the signal --------------------------

def _loop(make_routine, tmp_path):
    ctx = run_context(make_routine(slug="cfgr"), "20260827-070000",
                      server=server_config(libraries_home=tmp_path / "libraries"),
                      deliberation="standard")

    class _Loop:
        def __init__(self):
            self.ctx = ctx
            self.messages: list[dict] = []
            self.applied_signals: dict[str, str] = {}
            self._finish_reserved = False

    return _Loop(), ctx.run_dir


def _signal(run_dir, fields, values, ts="2026-08-27T07:05:00+02:00"):
    from rsched.core.paths import atomic_write_json
    atomic_write_json(run_dir / "control.json",
                      {"config_change": {"fields": fields, "values": values, "ts": ts}})


def test_live_run_adopts_the_live_half_and_is_told_about_both(make_routine, tmp_path):
    from rsched.engine.loop.switches import apply_config_change

    loop, run_dir = _loop(make_routine, tmp_path)
    before = loop.ctx.budgets.max_turns
    _signal(run_dir, ["budgets", "deliberation", "models"],
            {"budgets": {"max_turns": before + 40}, "deliberation": "think-on-paper",
             "models": {"main": "other"}})
    apply_config_change(loop)

    # adopted, at this boundary
    assert loop.ctx.budgets.max_turns == before + 40
    assert loop.ctx.deliberation == "think-on-paper"
    # and TOLD — about the fields that waited as much as the ones that landed
    note = loop.messages[-1]["content"]
    assert "ENGINE NOTE" in note
    assert "IN EFFECT NOW" in note and "budgets" in note and "deliberation" in note
    assert "NEXT RUN" in note and "models" in note


def test_the_signal_is_edge_triggered_not_re_fired_every_turn(make_routine, tmp_path):
    """Same discipline as the model/deliberation/rule switches — otherwise every turn boundary
    re-injects the same note for the rest of the run."""
    from rsched.engine.loop.switches import apply_config_change

    loop, run_dir = _loop(make_routine, tmp_path)
    _signal(run_dir, ["budgets"], {"budgets": {"max_turns": 99}})
    apply_config_change(loop)
    apply_config_change(loop)
    apply_config_change(loop)
    assert len(loop.messages) == 1
    assert loop.ctx.budgets.max_turns == 99


def test_a_later_change_fires_again(make_routine, tmp_path):
    from rsched.engine.loop.switches import apply_config_change

    loop, run_dir = _loop(make_routine, tmp_path)
    _signal(run_dir, ["budgets"], {"budgets": {"max_turns": 99}})
    apply_config_change(loop)
    _signal(run_dir, ["budgets"], {"budgets": {"max_turns": 120}},
            ts="2026-08-27T07:09:00+02:00")
    apply_config_change(loop)
    assert len(loop.messages) == 2
    assert loop.ctx.budgets.max_turns == 120


def test_the_change_lands_in_the_transcript_not_only_in_the_prompt(make_routine, tmp_path):
    """It must be a visible in-flow event, never a second invisible mutation path."""
    import json

    from rsched.engine.loop.switches import apply_config_change

    loop, run_dir = _loop(make_routine, tmp_path)
    _signal(run_dir, ["deliberation"], {"deliberation": "brief"})
    apply_config_change(loop)
    events = [json.loads(x) for x in
              (run_dir / "transcript.jsonl").read_text().splitlines() if x.strip()]
    injected = [e for e in events if e.get("type") == "user_injection"]
    assert len(injected) == 1
    assert "configuration while you are running" in injected[0]["payload"]["text"]


def test_a_junk_value_does_not_kill_a_live_run(make_routine, tmp_path):
    """Best-effort per field: a value the run cannot use is the operator's to see on the page,
    never a crash mid-run — and the note still says the field changed."""
    from rsched.engine.loop.switches import apply_config_change

    loop, run_dir = _loop(make_routine, tmp_path)
    before = loop.ctx.budgets.max_turns
    _signal(run_dir, ["budgets", "deliberation"],
            {"budgets": {"max_turns": "not a number", "nonsense_key": 3},
             "deliberation": "no-such-level"})
    apply_config_change(loop)
    assert loop.ctx.budgets.max_turns == before          # unchanged, not corrupted
    assert loop.ctx.deliberation == "standard"           # an unknown level is ignored
    assert "budgets" in loop.messages[-1]["content"]     # but the run is still told


def test_no_signal_is_a_no_op(make_routine, tmp_path):
    from rsched.engine.loop.switches import apply_config_change

    loop, _run_dir = _loop(make_routine, tmp_path)
    apply_config_change(loop)
    assert loop.messages == []


# ---- the web half ---------------------------------------------------------------------------

def test_patch_tells_a_live_run_and_stays_quiet_otherwise(api_client, make_routine):
    """The emitter is a no-op with nothing running — a config edit between runs needs no note,
    the next boot reads the file."""
    from rsched.core.paths import atomic_write_json, read_json

    c, _tmp = api_client
    d = make_routine(slug="livecfg")
    r = c.patch("/api/routines/livecfg", json={"budgets": {"max_turns": 55}})
    assert r.status_code == 200 and "told_live_run" not in r.json()

    run_dir = d / "runs" / "20260827-070000"
    run_dir.mkdir(parents=True)
    atomic_write_json(run_dir / "status.json",
                      {"run_id": "livecfg:20260827-070000", "state": "running", "turn": 2})
    r = c.patch("/api/routines/livecfg", json={"budgets": {"max_turns": 88}, "improve": False})
    assert r.status_code == 200 and r.json()["told_live_run"] is True
    sig = read_json(run_dir / "control.json")["config_change"]
    assert sorted(sig["fields"]) == ["budgets", "improve"]
    assert sig["values"]["budgets"] == {"max_turns": 88}
    assert sig["ts"]


@pytest.mark.parametrize("field", ["budgets", "deliberation", "grants"])
def test_the_designed_live_fields_are_classified_live(field):
    """The three F337 names as adoptable. Pinned so a later edit cannot quietly demote one."""
    assert configflow.CLASSIFICATION[field][0] == configflow.LIVE


@pytest.mark.parametrize("field", ["models", "schedule", "workflow"])
def test_the_designed_next_run_fields_are_classified_next_run(field):
    assert configflow.CLASSIFICATION[field][0] == configflow.NEXT_RUN
