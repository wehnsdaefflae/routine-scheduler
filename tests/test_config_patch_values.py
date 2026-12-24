"""A `config_patch`'s VALUES, judged where the record is written (`settings/config_values.py`)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from helpers import server_for, transcript_events
from rsched.config.base import DECISION_ROLES, MODEL_KINDS, ROUTINE_MODEL_ROLES
from rsched.config.outcome import MAX_MEASURES
from rsched.config.schedule import SPEC_KEYS
from rsched.engine.loop.runtime import run_routine
from rsched.settings.config_bridge import (
    capability_removal,
    capability_value,
    grant_value,
    outcome_value,
    role_value,
    schedule_value,
)
from scripted_endpoint import finish

TS = "20261106-020000"

#: An instance that serves one chat model and one decision model — the two catalogs a `models:`
#: role resolves through, kept apart because a chat name is not a decision name.
CATALOG = SimpleNamespace(models={"Sonnet": object()}, decision_models={"jev": object()})

MEASURE = {"id": "fixes_shipped", "label": "fixes shipped", "kind": "count", "better": "higher"}


def _outcome(n: int) -> dict:
    return {"principal": "Mark",
            "measures": [{**MEASURE, "id": f"m{i}"} for i in range(n)]}


# ---------------------------------------------------------------- the measured cases


def test_seven_measures_is_refused_at_filing_and_names_the_cap():
    """The 2026-11-06 case: five clicks on a contract one measure over the cap."""
    why = outcome_value({"outcome": _outcome(MAX_MEASURES + 1)})
    assert "measures" in why
    assert str(MAX_MEASURES) in why                  # the cap, offered rather than hidden
    assert "read and not take" in why or "clears one" in why
    assert '"principal"' in why                      # the shape, so the next filing is right


def test_a_role_naming_a_model_the_instance_cannot_serve_is_refused_at_filing():
    """The 2026-11-06 case: four clicks on `models.tool_call`."""
    why = role_value(CATALOG, {"models": {"tool_call": "claude-haiku-9"}})
    assert "models.tool_call" in why and "claude-haiku-9" in why
    assert "Sonnet" in why                           # what this instance does serve
    assert "read and not take" in why


def test_the_refusal_distinguishes_the_two_catalogs():
    """A DECISION role names a decision model, so a chat name there is refused — and the
    refusal must send the reader to the right settings page, not the chat catalog."""
    why = role_value(CATALOG, {"models": {"decision": "Sonnet"}})
    assert "decision model" in why and "jev" in why
    chat = role_value(CATALOG, {"models": {"main": "jev"}})
    assert "catalog model" in chat and "Sonnet" in chat


# ---------------------------------------------------------------- never stricter than the apply


def test_what_the_apply_accepts_is_never_refused_here():
    """THE standing property. Each line is something `api_routine_patch` would have applied."""
    assert outcome_value({"outcome": _outcome(MAX_MEASURES)}) == ""
    assert outcome_value({"outcome": None}) == ""        # the one spelling of "clear it"
    assert outcome_value({"budgets": {"max_turns": 9}}) == ""
    assert outcome_value({}) == "" and outcome_value(None) == ""
    assert role_value(CATALOG, {"models": {"main": "Sonnet"}}) == ""
    assert role_value(CATALOG, {"models": {"decision": "jev"}}) == ""
    # blanking a role is how the apply clears it back to the instance default
    assert role_value(CATALOG, {"models": {"main": ""}}) == ""
    assert role_value(CATALOG, {"models": {"uncensored": None}}) == ""
    assert role_value(CATALOG, {}) == "" and role_value(CATALOG, None) == ""
    # shape errors belong to the patch models; a non-mapping must not crash this check
    assert role_value(CATALOG, {"models": "Sonnet"}) == ""
    assert outcome_value({"outcome": "Mark"}) != ""      # judged, not crashed


@pytest.mark.parametrize("role", sorted(ROUTINE_MODEL_ROLES))
def test_every_declared_role_is_proposable_with_a_name_the_instance_serves(role):
    """Anti-drift: the check reads the config's own role lists, so a role added to
    `ROUTINE_MODEL_ROLES` is proposable the same day — through whichever catalog it resolves."""
    name = "jev" if role in DECISION_ROLES else "Sonnet"
    assert role_value(CATALOG, {"models": {role: name}}) == ""


def test_a_chat_role_is_never_judged_against_the_decision_catalog():
    """The reason `rolecatalog.roles_problem` is not reused: it checks every role against the CHAT
    catalog, which would refuse a valid `decision` proposal."""
    for role in MODEL_KINDS:
        assert role_value(CATALOG, {"models": {role: "jev"}}) != ""
    for role in DECISION_ROLES:
        assert role_value(CATALOG, {"models": {role: "Sonnet"}}) != ""


# ------------------------------------------- the schedule and the grant rows (2026-12-12)


def test_an_unknown_cadence_is_refused_at_filing_and_names_the_vocabulary():
    """The 2026-12-12 case: a card proposing `every_n_minutes` answered the click `invalid
    schedule: unknown frequency 'every_n_minutes'`."""
    why = schedule_value({"schedule": {"friendly": {"frequency": "every_n_minutes",
                                                    "minutes": 15}}})
    assert "schedule" in why
    for cadence in SPEC_KEYS:                        # the vocabulary, offered rather than hidden
        assert cadence in why
    assert "weekdays" in why and "0=Sunday" in why   # the key readers get wrong
    assert "read and not take" in why


def test_a_stray_cadence_key_and_a_bad_value_are_both_refused():
    """The two refusal voices the apply has — the spec's 422 on a stray key, the translator's
    400 on a value — both have to reach the writer at filing."""
    stray = schedule_value({"schedule": {"friendly": {"frequency": "daily", "hour": 16}}})
    assert "hour" in stray and "time" in stray
    bad = schedule_value({"schedule": {"friendly": {"frequency": "daily", "time": "25:00"}}})
    assert "25:00" in bad
    assert schedule_value({"schedule": {"cron": "not a cron"}}) != ""
    assert schedule_value({"schedule": {"friendly": {"frequency": "weekly", "time": "09:00",
                                                     "weekdays": [9]}}}) != ""


def test_a_true_grant_row_for_a_util_is_refused_at_filing():
    """The 2026-12-12 case: `{"util:browser-session": true}` filed clean and the click answered
    `a true row is only valid for secret:*` — twice, on two different cards."""
    why = grant_value({"grants": {"util:browser-session": True, "util:mail:send": True}})
    assert "util:browser-session" in why
    assert "secret:" in why                          # which class a true row IS legal for
    assert "permissions" in why                      # the shape that actually grants a util
    assert "read and not take" in why


def test_the_schedule_and_grant_checks_are_never_stricter_than_the_apply():
    """THE standing property for both new fields. Each line is something the apply takes."""
    for friendly in ({"frequency": "manual"}, {"frequency": "disabled"},
                     {"frequency": "hourly", "minute": 0},
                     {"frequency": "daily", "time": "09:00"},
                     {"frequency": "weekly", "time": "09:00", "weekdays": [2, 4]},
                     {"frequency": "monthly", "time": "09:00", "day": 1},
                     {"frequency": "custom", "cron": "0 3 * * 1"}):
        assert schedule_value({"schedule": {"friendly": friendly}}) == "", friendly
    assert schedule_value({"schedule": {"cron": "0 3 * * 1", "tz": "Europe/Berlin"}}) == ""
    assert schedule_value({"schedule": None}) == ""      # "not sent" is not a bad value
    assert schedule_value({"budgets": {"max_turns": 9}}) == ""
    assert schedule_value({}) == "" and schedule_value(None) == ""
    # a DENIAL is legal for every class, and a true row for a secret is the one true row
    assert grant_value({"grants": {"secret:FAU_USER": True}}) == ""
    assert grant_value({"grants": {"util:mail:send": False, "machine:gpu-box": False}}) == ""
    assert grant_value({"grants": {}}) == "" and grant_value({"grants": None}) == ""
    assert grant_value({}) == "" and grant_value(None) == ""
    # shape errors belong to the patch models; a non-mapping must not crash either check
    assert schedule_value({"schedule": "daily"}) != ""   # judged, not crashed
    assert grant_value({"grants": "yes"}) != ""


def test_every_cadence_the_translator_knows_is_proposable():
    """Anti-drift: the check asks `schedule.SPEC_KEYS` through the apply's own model, so a
    cadence added to the translator is proposable the same day."""
    for cadence, keys in SPEC_KEYS.items():
        spec = {"frequency": cadence}
        for key in keys:
            spec[key] = {"minute": 0, "time": "09:00", "weekdays": [1], "day": 1,
                         "cron": "0 3 * * 1"}[key]
        assert schedule_value({"schedule": {"friendly": spec}}) == "", cadence


# ------------------------------------------- a capability the floor would discard (2026-11-07)


def _library(server, **docs: str) -> None:
    """Write permission docs with their `requires:` into the server's library."""
    home = server.permissions_home
    home.mkdir(parents=True, exist_ok=True)
    for slug, requires in docs.items():
        home.joinpath(f"{slug}.md").write_text(
            f"---\ntags: [a, b, c]\nrequires:\n{requires}\n---\n"
            f"# permission: {slug} — for tests\n\nbody\n", encoding="utf-8")


def _ctx(server, routine_dir):
    return SimpleNamespace(server=server, root_routine_dir=routine_dir)


def test_a_capability_no_held_permission_requires_is_refused_at_filing(make_routine):
    """THE 2026-11-06 case, and the one shape where the apply button is not dead but LYING."""
    asker = make_routine(slug="improver")
    target = make_routine(slug="coachr")
    server = server_for(asker)
    _library(server, **{"util-authoring": "  actions: [write_util]",
                        "recipe-authoring": "  actions: [write_recipe]"})
    import yaml as _yaml
    raw = _yaml.safe_load(target.joinpath("routine.yaml").read_text())
    raw["permissions"] = ["util-authoring"]
    raw["capabilities"] = {"actions": ["write_util"]}
    target.joinpath("routine.yaml").write_text(_yaml.safe_dump(raw), encoding="utf-8")

    why = capability_value(_ctx(server, asker),
                           {"capabilities": {"actions": ["write_recipe"]}}, "coachr")
    assert "write_recipe" in why
    assert "floored away" in why                       # what happens, not just "refused"
    assert "util-authoring" in why                     # what the target actually holds
    assert "recipe-authoring" in why                   # the doc that would carry it
    assert "report success" in why                     # WHY silence is the harm here
    # and the correct filing passes — the refusal asks for something that works
    assert capability_value(_ctx(server, asker),
                            {"permissions": ["util-authoring", "recipe-authoring"],
                             "capabilities": {"actions": ["write_recipe"]}}, "coachr") == ""


def test_the_capability_check_is_never_stricter_than_the_floor(make_routine):
    """The standing property, for this check: everything the apply would KEEP passes."""
    d = make_routine(slug="selfr")
    server = server_for(d)
    _library(server, **{"util-authoring": "  actions: [write_util]",
                        "messaging": "  utils: [signal:send]"})
    import yaml as _yaml
    raw = _yaml.safe_load(d.joinpath("routine.yaml").read_text())
    raw["permissions"] = ["util-authoring"]
    raw["capabilities"] = {"actions": ["write_util"]}
    d.joinpath("routine.yaml").write_text(_yaml.safe_dump(raw), encoding="utf-8")
    ctx = _ctx(server, d)

    assert capability_value(ctx, {"capabilities": {"actions": ["write_util"]}}) == ""
    # the SETTINGS half needs no permission behind it and must never be refused
    assert capability_value(ctx, {"capabilities": {"runs": "all", "confirm": "never"}}) == ""
    assert capability_value(ctx, {"capabilities": {}}) == ""
    assert capability_value(ctx, {"budgets": {"max_turns": 9}}) == ""
    assert capability_value(ctx, {}) == "" and capability_value(ctx, None) == ""
    # a non-mapping is the patch models' problem, not this check's — it must not crash
    assert capability_value(ctx, {"capabilities": ["write_util"]}) == ""
    # a target that cannot be loaded is not this check's to refuse
    assert capability_value(ctx, {"capabilities": {"actions": ["write_recipe"]}}, "nosuch") == ""
    # the util grain: the covering doc reserves `signal:send`, so that entry survives
    assert capability_value(ctx, {"permissions": ["util-authoring", "messaging"],
                                  "capabilities": {"utils": ["signal:send"]}}) == ""
    # …and a util no held doc reserves is refused, naming the doc that would carry it
    why = capability_value(ctx, {"capabilities": {"utils": ["signal:send"]}})
    assert "signal:send" in why and "messaging" in why


def _holder(make_routine, caps: dict):
    d = make_routine(slug="optr")
    server = server_for(d)
    _library(server, **{"recipe-authoring": "  actions: [write_recipe]",
                        "util-authoring": "  actions: [write_util]"})
    import yaml as _yaml
    raw = _yaml.safe_load(d.joinpath("routine.yaml").read_text())
    raw["permissions"], raw["capabilities"] = ["recipe-authoring", "util-authoring"], caps
    d.joinpath("routine.yaml").write_text(_yaml.safe_dump(raw), encoding="utf-8")
    return _ctx(server, d)


def test_dropping_a_capability_a_held_permission_requires_is_refused(make_routine):
    """The 2026-12-18 cards: a mapping-only patch to drop `write_recipe` while the routine kept
    `recipe-authoring` — the apply raises it straight back and reports success."""
    ctx = _holder(make_routine, {"actions": ["write_recipe", "write_util"],
                                 "config_confirm": "own_fields"})
    why = capability_removal(ctx, {"capabilities": {"actions": ["write_util"],
                                                    "config_confirm": "own_fields"}})
    assert "dropping 'write_recipe' does nothing" in why
    assert "'recipe-authoring'" in why                  # the permission that brings it back
    assert '{"permissions": [\'util-authoring\']}' in why   # the patch that works
    # …and that patch passes: dropping the permission is what removes the capability
    assert capability_removal(ctx, {"permissions": ["util-authoring"]}) == ""


def test_a_setting_the_patch_omits_is_refused_as_a_silent_reset(make_routine):
    ctx = _holder(make_routine, {"actions": ["write_recipe", "write_util"],
                                 "config_confirm": "own_fields"})
    why = capability_removal(ctx, {"capabilities": {"actions": ["write_recipe", "write_util"]}})
    assert "omits 'config_confirm'" in why and "'own_fields'" in why and "'always'" in why
    # naming the value, or the reset itself, makes it a proposal and passes
    assert capability_removal(ctx, {"capabilities": {"actions": ["write_recipe", "write_util"],
                                                     "config_confirm": "own_fields"}}) == ""
    assert capability_removal(ctx, {"capabilities": {"actions": ["write_recipe", "write_util"],
                                                     "config_confirm": "always"}}) == ""
    # a patch with no mapping, or an unloadable target, is not this check's
    assert capability_removal(ctx, {"budgets": {"max_turns": 9}}) == ""
    assert capability_removal(ctx, {"capabilities": {}}, "nosuch") == ""


# ---------------------------------------------------------------- wired into the ask


def test_the_checks_are_wired_into_the_ask_so_no_record_is_filed(make_routine, scripted):
    """End to end through `ask_user`: the run is told on the turn that files the ask, and the
    Decisions page never gets a button that 422s. Unwired, every assertion above still passes.
    """
    d = make_routine(slug="contractor")
    scripted([
        {"say": "propose my contract", "kind": "ask_user", "mode": "deferred",
         "question": "Adopt this outcome contract?",
         "config_patch": {"outcome": _outcome(MAX_MEASURES + 1)}},
        finish(),
    ])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    assert status == "ok"
    assert not list((d / "questions" / "pending").glob("*.json"))
    obs = next(e for e in transcript_events(run_dir)
               if e["type"] == "observation" and e["payload"].get("error"))
    assert "measures" in obs["payload"]["error"]
    assert str(MAX_MEASURES) in obs["payload"]["error"]


def test_an_unfileable_cadence_never_reaches_the_decisions_page(make_routine, scripted):
    """End to end for the 2026-12-12 case: the run is told while it can still fix the spec, and
    no record is written. Unwired in `resolve`, every assertion above this still passes."""
    d = make_routine(slug="cadencer")
    scripted([
        {"say": "propose a cadence", "kind": "ask_user", "mode": "deferred",
         "question": "Run this every quarter hour?",
         "config_patch": {"schedule": {"friendly": {"frequency": "every_n_minutes",
                                                    "minutes": 15}}}},
        finish(),
    ])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    assert status == "ok"
    assert not list((d / "questions" / "pending").glob("*.json"))
    obs = next(e for e in transcript_events(run_dir)
               if e["type"] == "observation" and e["payload"].get("error"))
    assert "every_n_minutes" in obs["payload"]["error"]
    assert "hourly" in obs["payload"]["error"]        # the cadence he probably meant
