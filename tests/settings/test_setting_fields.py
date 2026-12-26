"""Each setting has one comparable form, so that a routine, a pattern and a proposal are told apart by
what they mean and not by how they are spelled."""

from __future__ import annotations

import pytest

from rsched.config import load_routine
from rsched.permissions.grantpolicy import load_policy
from rsched.settings import fields

HOOK = {"type": "webhook", "cooldown_s": 60}
GOAL = {"text": "submitted", "judge": "run"}


@pytest.mark.parametrize(("key", "mine", "theirs", "same"), [
    ("rules", ["b", "a"], ["a", "b", "a"], True),
    # its id, its token and when it was made are the trigger's identity, not its setting
    ("triggers", [{**HOOK, "id": "t-1", "token": "x", "created": "x"}],
     [{**HOOK, "id": "t-9", "created": "y"}], True),
    ("triggers", [HOOK], [], False),
    # a default left out, and the same one spelled
    ("triggers", [{"id": "t-1", "type": "webhook", "token": "x"}], [HOOK], True),
    ("triggers", [{"type": "webhook"}], [{**HOOK, "cooldown_s": 5}], False),
    # how far a run says it got is no part of what a person wrote
    ("finish_line",
     {"until": "", "outcomes": [{**GOAL, "id": "g1", "date": "", "status": "open",
                                 "distance": "two left", "distance_run": "r:3",
                                 "distance_ts": "t"}]},
     {"outcomes": [GOAL]}, True),
    ("finish_line", {"outcomes": [GOAL]}, {"outcomes": [{**GOAL, "judge": "you"}]}, False),
])
def test_two_values_compare_by_what_they_mean(key, mine, theirs, same):
    assert fields.equal(key, mine, theirs) is same


def test_a_difference_names_what_was_added_and_removed():
    row = fields.diff({"rules": ["a", "b"]}, {"rules": ["b", "c"]}, ["rules"])["rules"]
    assert (row["added"], row["removed"]) == (["c"], ["a"])


def test_a_routine_departs_only_where_its_pattern_says_something_else():
    assert fields.overrides({"rules": ["a"], "keep_runs": 30, "tags": ["x"]},
                            {"rules": ["a"], "keep_runs": 10}) == ["keep_runs"]


@pytest.mark.parametrize("caps", [
    {"actions": [], "utils": []},
    {"actions": [], "utils": [], "runs": "none", "confirm": "never"},
    {"actions": [], "utils": [], "runs": "all", "reminders": "global",
     "rule_confirm": "creations", "remind_confirm": "never"}])
def test_the_page_reads_a_setting_the_way_the_run_enforces_it(tmp_path, caps):
    """A mapping that leaves a setting out holds what the run reads for it, not what a new
    routine starts with: shown otherwise, the page would report what the engine never gave.
    """
    shown = fields.effective_capabilities(caps)
    policy = load_policy(tmp_path / "permissions", [], caps)
    assert (shown["confirm"], shown["rule_confirm"], shown["remind_confirm"],
            shown["reminders"], shown["runs"]) == (
        policy.confirm, policy.rule_confirm, policy.remind_confirm, policy.reminders,
        policy.run_history)


def test_a_snapshot_holds_every_setting(make_routine):
    cfg, _ = load_routine(make_routine())
    shown = fields.snapshot(cfg)
    assert set(shown) == set(fields.BY_KEY)
    assert shown["schedule"]["friendly"]["frequency"] == "weekly"
