"""A `config_patch`'s INNER keys, judged where the record is written (F737)."""

from __future__ import annotations

import pytest

from helpers import server_for, transcript_events
from rsched.config.base import DEFAULT_BUDGETS, EFFORT_LEVELS, MODEL_KINDS, ROUTINE_MODEL_ROLES
from rsched.engine.loop.runtime import run_routine
from rsched.settings.config_bridge import patch_nested
from scripted_endpoint import finish

TS = "20261020-070000"


def test_the_measured_case_is_refused_and_names_the_key_and_the_vocabulary():
    """The exact patch of 2026-10-20, and the refusal has to teach the right name."""
    why = patch_nested({"budgets": {"max_turns": 600, "max_minutes": 900}})
    assert "max_minutes" in why
    assert "max_wall_clock_min" in why          # the name he actually wanted, offered
    assert "read and not take" in why           # the standard it is enforcing


def test_the_capabilities_patch_that_was_approved_and_did_nothing_is_refused():
    """F1019's measured case: grant-hunter's `{"capabilities": {"write_util": true}}` was
    filed, offered and APPROVED — and floored away to nothing while the apply reported success,
    because `write_util` is not a capability SETTING: the grant's real spelling is a top-level
    `permissions:` entry. Its answered row then read `config_patch_applied: false`, literally
    true and operationally misleading, and 2 of 5 spot-checked `false` rows were exactly this.
    `capability_value` could not catch it either: it reads the `actions`/`utils` LISTS, and a
    patch carrying neither reaches it as an empty question.
    """
    why = patch_nested({"capabilities": {"write_util": True}})
    assert "write_util" in why
    assert "actions" in why                     # the vocabulary that exists, offered
    assert "permissions" in why                 # and WHERE the grant actually lives
    assert "util-authoring" in why


def test_the_capabilities_refusal_names_the_fate_the_apply_would_deal_it():
    """The two field classes fail DIFFERENTLY and the message must not blur them: a stray
    budgets key is REFUSED by the apply (a decision he can read and not take), a stray
    capabilities key is FLOORED while the apply reports SUCCESS (a decision he took that did
    nothing). Telling him the wrong one sends him looking in the wrong place.
    """
    caps = patch_nested({"capabilities": {"write_util": True}})
    budgets = patch_nested({"budgets": {"max_minutes": 900}})
    assert "SUCCESS" in caps and "read and not take" not in caps
    assert "read and not take" in budgets and "SUCCESS" not in budgets
    # and the noun is a real word: `field[:-1]` would have said "capabilitie"
    assert "capabilitie " not in caps and "capability setting" in caps


def test_a_legitimate_capabilities_patch_still_passes():
    """The whole block is settings-plus-two-lists, and every one of them must stay fileable —
    a check that refused the real vocabulary would cost more than the gap it closed.
    """
    from rsched.config.base import DEFAULT_CAPABILITIES

    assert patch_nested({"capabilities": {"actions": ["write_util"], "utils": ["mail"],
                                          "confirm": "creations", "runs": "last",
                                          "reminders": "local"}}) == ""
    for setting in DEFAULT_CAPABILITIES:
        assert patch_nested({"capabilities": {setting: DEFAULT_CAPABILITIES[setting]}}) == "", \
            f"the real setting {setting!r} was refused"
    assert patch_nested({"capabilities": 3}) == ""          # shape is the apply's job
    assert patch_nested({"permissions": ["util-authoring"]}) == ""   # the right spelling


def test_every_capability_setting_the_loader_keeps_is_fileable():
    """The filing check reads the vocabulary the APPLY reads, not a shorter one: judging
    `capabilities` against `DEFAULT_CAPABILITIES` (what a routine with NO block of its own
    means, five keys) refused `rule_confirm`, `remind_confirm`, `config_confirm` and `jobs`,
    which `capabilities.normalize_capabilities` — the loader every routine goes through — keeps and
    the apply accepts, so a filing check stricter than the apply refused working proposals.
    """
    from rsched.permissions.capabilities import SETTING_DEFAULTS

    for setting, value in SETTING_DEFAULTS.items():
        assert patch_nested({"capabilities": {setting: value}}) == "", \
            f"the real capability setting {setting!r} was refused at filing"


def test_a_well_formed_patch_passes_untouched():
    assert patch_nested({"budgets": {"max_turns": 600, "max_wall_clock_min": 900}}) == ""
    assert patch_nested({"routine": "suedlink-wlf", "budgets": {"max_cost": -1}}) == ""
    assert patch_nested({"models": {"main": "some-catalog-name"}}) == ""
    assert patch_nested({"efforts": {"main": "high"}}) == ""
    assert patch_nested({"efforts": {"main": None}}) == ""      # null = provider's default
    assert patch_nested({}) == ""
    assert patch_nested(None) == ""


def test_a_mapping_field_that_is_not_a_mapping_is_left_to_the_apply():
    """Shape errors are the patch models' job; this check is about VOCABULARY, and must not
    crash on a value it was not asked about."""
    assert patch_nested({"budgets": 900}) == ""
    assert patch_nested({"budgets": None}) == ""
    assert patch_nested({"efforts": ["main"]}) == ""


def test_model_roles_and_effort_levels_are_judged_too():
    assert "decision_media" in patch_nested({"models": {"main_model": "x"}})
    assert "mian" in patch_nested({"efforts": {"mian": "high"}})
    bad_level = patch_nested({"efforts": {"main": "highest"}})
    assert "highest" in bad_level and "xhigh" in bad_level
    # a DECISION role is a models: role but not an efforts: one — efforts takes chat roles only
    assert patch_nested({"models": {"decision": "jev"}}) == ""
    assert "decision" in patch_nested({"efforts": {"decision": "high"}})


@pytest.mark.parametrize("name", sorted(DEFAULT_BUDGETS))
def test_every_budget_the_loader_keeps_is_accepted_at_filing(name):
    """THE anti-drift pin: the filing check reads `DEFAULT_BUDGETS`, never a copy of it, so a
    budget added to the loader is proposable the same day."""
    assert patch_nested({"budgets": {name: 1}}) == ""


@pytest.mark.parametrize("role", sorted(ROUTINE_MODEL_ROLES))
def test_every_model_role_the_config_declares_is_accepted_at_filing(role):
    assert patch_nested({"models": {role: "a-name"}}) == ""


@pytest.mark.parametrize("level", sorted(EFFORT_LEVELS))
@pytest.mark.parametrize("role", sorted(MODEL_KINDS))
def test_every_effort_role_and_level_pair_is_accepted_at_filing(role, level):
    assert patch_nested({"efforts": {role: level}}) == ""


def test_the_check_is_wired_into_the_ask_so_no_record_is_filed(make_routine, scripted):
    """End to end through `ask_user`: the run is told at the turn that files the ask, and the
    Decisions page never gets a button that 422s. Unwired, every assertion above still passes.
    """
    d = make_routine(slug="budgeter")
    scripted([
        {"say": "raise my turns", "kind": "ask_user", "mode": "deferred",
         "question": "Raise the budget?",
         "config_patch": {"budgets": {"max_turns": 600, "max_minutes": 900}}},
        finish(),
    ])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    assert status == "ok"
    assert not list((d / "questions" / "pending").glob("*.json"))
    obs = next(e for e in transcript_events(run_dir)
               if e["type"] == "observation" and e["payload"].get("error"))
    assert "max_minutes" in obs["payload"]["error"]
    assert "max_wall_clock_min" in obs["payload"]["error"]
