"""A settings change a run proposes is judged when it is filed, by what the apply would do with it: one
the user could only read and not take is refused to the run, and never one the apply would take."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from rsched.config.base import (
    DECISION_ROLES,
    DEFAULT_BUDGETS,
    EFFORT_LEVELS,
    MODEL_KINDS,
    ROUTINE_MODEL_ROLES,
)
from rsched.config.outcome import MAX_MEASURES
from rsched.config.schedule import SPEC_KEYS
from rsched.permissions.capabilities import SETTING_DEFAULTS
from rsched.settings.config_bridge import standing_problem

#: One chat model and one decision model: a role resolves through the catalog of its own kind.
SERVER = SimpleNamespace(models={"Sonnet": object()}, decision_models={"jev": object()},
                         machines={})


def _outcome(measures: int) -> dict:
    return {"principal": "Alex", "measures": [
        {"id": f"m{i}", "label": "fixes shipped", "kind": "count", "better": "higher"}
        for i in range(measures)]}


def _daily(**spec) -> dict:
    return {"schedule": {"friendly": {"frequency": "daily", **spec}}}


@pytest.mark.parametrize(("patch", "says"), [
    ({"budgets": {"max_turns": 600, "max_minutes": 900}}, ("max_minutes", "max_wall_clock_min")),
    ({"models": {"main_model": "Sonnet"}}, ("main_model", "decision_media")),
    ({"models": {"tool_call": "claude-haiku-9"}},
     ("models.tool_call", "claude-haiku-9", "catalog model", "Sonnet")),
    ({"models": {"decision": "Sonnet"}}, ("decision model", "jev")),
    ({"models": {"main": "jev"}}, ("catalog model", "Sonnet")),
    ({"efforts": {"mian": "high"}}, ("mian",)),
    ({"efforts": {"main": "highest"}}, ("highest", "xhigh")),
    # a decision model has no effort to set
    ({"efforts": {"decision": "high"}}, ("decision",)),
    ({"outcome": _outcome(MAX_MEASURES + 1)}, ("measures", str(MAX_MEASURES), '"principal"')),
    ({"outcome": "Alex"}, ("outcome",)),
    (_daily(frequency="every_n_minutes", minutes=15), (*SPEC_KEYS, "weekdays", "0=Sunday")),
    (_daily(hour=16), ("hour", "time")),
    (_daily(time="25:00"), ("25:00",)),
    (_daily(frequency="weekly", time="09:00", weekdays=[9]), ("schedule",)),
    ({"schedule": {"cron": "not a cron"}}, ("not a cron", "a five-field cron as")),
    ({"schedule": "daily"}, ("schedule",)),
    # a true row for anything but a secret grants nothing: a util comes with a permission
    ({"grants": {"util:browser-session": True, "util:mail:send": True}},
     ("util:browser-session", "secret:", "permissions")),
    ({"grants": "yes"}, ("grants",)),
    *(({field: value}, (field, "valid dictionary")) for field, value in (
        ("budgets", 900), ("efforts", ["main"]), ("models", "Sonnet"), ("capabilities", 3))),
])
def test_a_change_the_apply_would_refuse_is_refused_at_filing(patch, says):
    """The refusal carries what would have been accepted, so the next filing is right."""
    why = standing_problem(SERVER, patch)
    assert why and [part for part in says if part not in why] == []


@pytest.mark.parametrize(("patch", "fate", "other"), [
    ({"capabilities": {"write_util": True}}, "SUCCESS", "read and not take"),
    ({"budgets": {"max_minutes": 900}}, "read and not take", "SUCCESS"),
])
def test_the_refusal_names_what_the_apply_would_have_done(patch, fate, other):
    """A stray budget is refused by the apply. A stray capability is floored away while the apply
    reports success, which sends the user looking somewhere else entirely."""
    why = standing_problem(SERVER, patch)
    assert fate in why and other not in why


def test_a_capability_that_is_really_a_permission_is_sent_there():
    """Read as a setting it names nothing, and it carries no list for the floor to judge."""
    why = standing_problem(SERVER, {"capabilities": {"write_util": True}})
    assert all(part in why for part in (
        "write_util", "capability setting", "actions", "permissions", "util-authoring"))


# ---- never stricter than the apply -----------------------------------------------------------

@pytest.mark.parametrize("patch", [
    {}, None, {"tags": ["a"]},
    {"budgets": {"max_turns": 600, "max_wall_clock_min": 900}}, {"budgets": {"max_cost": -1}},
    # null leaves the level to the provider, and an empty name gives the role back
    {"efforts": {"main": None}}, {"models": {"main": ""}}, {"models": {"uncensored": None}},
    {"outcome": _outcome(MAX_MEASURES)}, {"outcome": None},
    {"schedule": None}, {"schedule": {"cron": "0 3 * * 1", "tz": "Europe/Berlin"}},
    # a denial is legal for every class, and a secret is what a true row can grant
    {"grants": {"secret:EDU_USER": True}}, {"grants": None}, {"grants": {}},
    {"grants": {"util:mail:send": False, "machine:gpu-box": False}},
    {"permissions": ["util-authoring"]},
    {"capabilities": {"actions": ["write_util"], "utils": ["mail"], "confirm": "creations"}},
    {"budgets": None},
])
def test_what_the_apply_takes_is_never_refused(patch):
    assert standing_problem(SERVER, patch) == ""


#: What each field may hold, read off the vocabularies the loader itself reads.
VOCABULARY = [
    *({"budgets": {name: 1}} for name in sorted(DEFAULT_BUDGETS)),
    *({"capabilities": {name: value}} for name, value in sorted(SETTING_DEFAULTS.items())),
    *({"models": {role: "jev" if role in DECISION_ROLES else "Sonnet"}}
      for role in sorted(ROUTINE_MODEL_ROLES)),
    *({"efforts": {role: level}} for role in sorted(MODEL_KINDS)
      for level in sorted(EFFORT_LEVELS)),
]


@pytest.mark.parametrize("patch", VOCABULARY, ids=str)
def test_everything_the_loader_keeps_can_be_proposed(patch):
    """A second list here would refuse, or never offer, what the config has just learned."""
    assert standing_problem(SERVER, patch) == ""


@pytest.mark.parametrize("cadence", sorted(SPEC_KEYS))
def test_every_cadence_the_translator_knows_can_be_proposed(cadence):
    values = {"minute": 0, "time": "09:00", "weekdays": [2, 4], "day": 1, "cron": "0 3 * * 1"}
    spec = {key: values[key] for key in SPEC_KEYS[cadence]}
    assert standing_problem(SERVER, _daily(frequency=cadence, **spec)) == ""


@pytest.mark.parametrize("role", sorted(ROUTINE_MODEL_ROLES))
def test_no_role_takes_a_name_from_the_other_catalog(role):
    other = "Sonnet" if role in DECISION_ROLES else "jev"
    assert standing_problem(SERVER, {"models": {role: other}}) != ""
