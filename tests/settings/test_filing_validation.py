"""Every writer of a proposed setting judges it as the accept would. The accept takes a whole draft or
none of it, so one value it refuses would cost the user every other change."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from pattern_seeds import seed_patterns
from rsched.core.paths import atomic_write_json
from rsched.settings import drafts, fields, patterns, validate
from rsched.settings.config_fields import validate_connections, validate_roots

#: A value the accept refuses, and what the refusal names: the key, or what was allowed instead.
REFUSED = [
    ("budgets", {"max_turns": 60, "max_minutes": 900}, "max_wall_clock_min"),
    # a util, where a sign-in provider belongs
    ("connections", {"edu-mail": {"scopes": ["read"]}}, "edu-mail"),
    ("connections", {"edu-mail": "alex"}, "edu-mail"),
    ("connections", {"google": {"scopes": ["read"]}}, "account label"),
    ("efforts", {"main": "turbo"}, "efforts"),
    ("efforts", {"no_such_role": "low"}, "no_such_role"),
    ("keep_runs", "lots", "keep_runs"),
    ("keep_runs", 0, "keep_runs"),
    ("no_such_setting", True, "no_such_setting"),
    ("fs_write_roots", ["work"], "not an absolute path"),
    ("fs_read_roots", ["./notes"], "not an absolute path"),
    ("fs_read_roots", ["~/notes", "~/.credentials"], "credential store"),
    ("fs_read_roots", ["~/.ssh"], "credential store"),
    # a plural bucket of names, where an entity id belongs
    ("grants", {"secrets": ["EDU_USER"]}, "is not an entity id"),
    ("grants", {"EDU_USER": True}, "is not an entity id"),
    ("grants", {"secret:EDU_USER": "yes"}, "grants"),
    ("grants", {"util:mail": True}, "grants"),
    # another setting's vocabulary
    ("capabilities", {"actions": ["shell"], "jobs": "all"}, "must be off or on"),
    ("capabilities", {"write_util": True}, "unknown key"),
    ("capabilities", {"actions": "shell"}, "must be a list"),
    ("deliberation", "ponder", "deliberation"),
    ("ladder_turn_interval", 1, "ladder_turn_interval"),
    ("oversight_turns", 1, "oversight_turns"),
    ("ladder", {"rung_height": 0}, "ladder"),
    ("ladder", {"depth": 3}, "ladder"),
    ("run_gate", {"enabled": True, "checks": []}, "run_gate"),
    ("run_gate", {"checks": [{"kind": "no-such-check"}]}, "run_gate"),
    ("schedule", {"friendly": {"frequency": "daily", "time": "25:00"}}, "25:00"),
    ("triggers", [{"type": "webook"}], "trigger"),
    ("triggers", [{"type": "webhook", "cooldown_s": "soon"}], "trigger"),
    ("triggers", [{"type": "webhook", "secret": "x"}], "trigger"),
    ("triggers", [{"type": "report"}], "trigger"),
]


@pytest.mark.parametrize(("key", "value", "names"), REFUSED)
def test_what_the_accept_would_refuse_is_stored_by_no_writer(tmp_path, key, value, names):
    """Neither as a routine's pending change nor in a pattern, which would propose it to every
    routine made from it. The refusal says what was wrong with it."""
    with pytest.raises(ValueError) as draft:
        drafts.write(tmp_path, "alpha", pattern=None, message="check", source="test",
                     changes={key: {"value": value, "reason": "x"},
                              "tags": {"value": ["kept"], "reason": "y"}})
    with pytest.raises(ValueError) as pattern:
        patterns.create(tmp_path / "library", "watcher", {
            "title": "Watcher", "summary": "s", "workflow": "w", "settings": {key: value}})
    assert names in str(draft.value) and names in str(pattern.value)
    assert drafts.read(tmp_path, "alpha") is None
    assert patterns.read(tmp_path / "library", "watcher") is None


@pytest.mark.parametrize(("key", "value"), [
    ("capabilities", {"actions": ["revise_util", "shell", "write_util"], "utils": ["mail"],
                      "confirm": "creations", "rule_confirm": "always",
                      "remind_confirm": "always", "config_confirm": "always", "runs": "last",
                      "reminders": "local", "jobs": "on"}),
    ("capabilities", {}), ("capabilities", None), ("capabilities", {"jobs": "off"}),
    ("connections", {"google": "user@example.org"}), ("connections", {}),
    ("efforts", {"main": "low"}), ("keep_runs", 30), ("deliberation", "standard"),
    ("fs_write_roots", ["~/git-repos/storefront", "/srv/data/"]), ("fs_read_roots", []),
    ("grants", {"secret:EDU_USER": True}), ("grants", {"util:mail": False}), ("grants", {}),
    ("ladder_turn_interval", 40), ("ladder", {"enabled": True}), ("ladder", {"rung_height": 2}),
    # the engine derives it: the one spelling below the floor
    ("oversight_turns", 0),
    ("run_gate", {"enabled": True}), ("run_gate", {"timeout_s": 60}),
    ("schedule", {"friendly": {"frequency": "daily", "time": "06:30"}}),
    ("schedule", {"friendly": {"frequency": "disabled"}}),
    # no field of the patch model holds these: judged by it, every list would be refused
    ("triggers", []), ("triggers", [{"type": "webhook", "cooldown_s": 900}]),
])
def test_what_the_accept_takes_can_be_proposed(key, value):
    """A judge stricter than the accept blocks changes that work."""
    assert validate.problem(key, value) == ""


@pytest.fixture
def server(tmp_path):
    """An instance holding one of everything a proposal may name."""
    atomic_write_json(tmp_path / "reminders" / "rem-1.json",
                      {"id": "rem-1", "regex": "rm -rf", "reach": "listed"})
    (tmp_path / "rules").mkdir()
    (tmp_path / "rules" / "outcome-first.md").write_text("# rule: outcome first\n",
                                                         encoding="utf-8")
    return SimpleNamespace(rules_home=tmp_path / "rules", reminders_home=tmp_path / "reminders",
                           machines={"real-box": {}}, models={"real-model": {}})


@pytest.mark.parametrize(("key", "held", "unknown"), [
    ("rules", ["outcome-first"], ["no-such-rule"]),
    ("reminders", ["rem-1"], ["rem-99"]),
    ("machines", ["real-box"], ["no-such-box"]),
    ("models", {"main": "real-model"}, {"main": "no-such-model"}),
])
def test_a_name_is_judged_against_the_instance_and_never_guessed(server, key, held, unknown):
    """With no instance to ask, a missing catalog is no evidence that the name is wrong."""
    assert validate.valid(key, held, server) and not validate.valid(key, unknown, server)
    assert validate.valid(key, unknown)


def test_every_shipped_pattern_can_be_proposed_whole(tmp_path):
    for p in seed_patterns():
        drafts.write(tmp_path, p["slug"], pattern=p["slug"], message="check", source="test",
                     changes={k: {"value": v, "reason": "x"} for k, v in p["settings"].items()})
        stored = drafts.read(tmp_path, p["slug"])
        assert stored is not None and set(stored["changes"]) == set(p["settings"]), p["slug"]


def test_filing_and_accepting_refuse_in_the_same_words(tmp_path):
    """One rule, and no copy of it that could come to differ."""
    with pytest.raises(ValueError) as filed:
        drafts.write(tmp_path, "alpha", pattern=None, message="check", source="creation",
                     changes={"fs_write_roots": {"value": ["work"], "reason": "x"}})
    with pytest.raises(HTTPException) as accepted:
        validate_roots("fs_write_roots", ["work"])
    assert str(filed.value) == accepted.value.detail


def test_a_refused_connection_names_its_field_and_the_way_out():
    """Naming the provider alone leaves the user guessing which of nine changes to take back."""
    with pytest.raises(HTTPException) as refused:
        validate_connections({"edu-mail": {"scopes": ["read"]}})
    detail = str(refused.value.detail)
    assert detail.startswith("connections:") and "edu-mail" in detail and "revert" in detail


def test_a_stored_draft_loses_only_the_changes_the_accept_would_refuse(tmp_path):
    """One written before a check existed must not be a dead end: a page that failed on it could
    not even show the user the draft to discard."""
    path = tmp_path / drafts.DIR / "alpha.json"
    atomic_write_json(path, {
        "created": "t", "source": "creation", "message": "check", "pattern": None, "changes": {
            "grants": {"value": {"secrets": ["EDU_USER"]}, "reason": "x"},
            "efforts": {"value": {"main": "turbo"}, "reason": "x"},
            "schedule": {"value": {"friendly": {"frequency": "weekly", "time": "18:00",
                                                "weekdays": [1]}}, "reason": "mondays"},
            "keep_runs": {"value": 12, "reason": "x"}}})
    assert set(drafts.read(tmp_path, "alpha")["changes"]) == {"schedule", "keep_runs"}
    left = drafts.prune(tmp_path, "alpha", {"keep_runs": 12, "efforts": {}}, assigned="")
    assert set(left["changes"]) == set(json.loads(path.read_text())["changes"]) == {"schedule"}


# ---- no field goes unjudged ------------------------------------------------------------------

#: The settings nothing can refuse beyond their shape. It only shrinks: a new setting gets the
#: accept's own check, not an excuse.
UNCHECKED = {"budgets", "improve", "permissions", "tags"}


def test_every_setting_is_judged_or_known_to_need_no_judging():
    """Read from the tables the code dispatches on. A setting in neither would be offered to the
    user untested, and one in both would claim a reason for a check that runs anyway."""
    checked = {*validate.semantic_checks(), *validate.whole_field_checks()}
    excused = validate.NO_SEMANTIC_CHECK
    assert set(fields.GOVERNABLE) - checked - set(excused) == set()
    assert checked & set(excused) == set()
    assert set(excused) <= UNCHECKED & set(fields.GOVERNABLE)
    assert all(why.strip() and not why.startswith("GAP") for why in excused.values())
