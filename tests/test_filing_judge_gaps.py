"""The nine fields D335 closed: the filing judge (`patterns/validate`) asks the ACCEPT route's own
validator, so a proposal it passes is one the accept takes — and, the other half, it is never
stricter, so a value the accept takes is never refused at filing."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from rsched.patterns.validate import problem


@pytest.fixture
def server(tmp_path):
    rules = tmp_path / "rules"
    rules.mkdir()
    (rules / "outcome-first.md").write_text("# rule: outcome first\n", encoding="utf-8")
    reminders = tmp_path / "reminders"
    reminders.mkdir()
    (reminders / "rem-20261201-000000-1.json").write_text(json.dumps(
        {"id": "rem-20261201-000000-1", "regex": "rm -rf", "reach": "listed"}), encoding="utf-8")
    return SimpleNamespace(rules_home=rules, reminders_home=reminders)


@pytest.mark.parametrize(("key", "bad", "good"), [
    ("deliberation", "ponder", "standard"),
    ("ladder_turn_interval", 1, 40),
    ("oversight_turns", 1, 0),          # 0 = derive it, the one spelling under the floor
    ("keep_runs", 0, 30),
    ("ladder", {"rung_height": 0}, {"enabled": True}),
    ("ladder", {"depth": 3}, {"rung_height": 2}),
    ("run_gate", {"enabled": True, "checks": []}, {"enabled": True}),
    ("run_gate", {"checks": [{"kind": "no-such-check"}]}, {"timeout_s": 60}),
    ("schedule", {"friendly": {"frequency": "daily", "time": "25:00"}},
     {"friendly": {"frequency": "daily", "time": "06:30"}}),
])
def test_each_field_is_refused_exactly_where_the_accept_refuses_it(key, bad, good):
    assert problem(key, bad), f"{key}: {bad!r} passed filing and would 400 on the accept"
    assert not problem(key, good), f"{key}: {good!r} is refused at filing: {problem(key, good)}"


def test_the_library_backed_fields_need_the_library_and_judge_against_it(server):
    assert problem("rules", ["no-such-rule"], server)
    assert not problem("rules", ["outcome-first"], server)
    assert problem("reminders", ["rem-20990101-000000-1"], server)
    assert not problem("reminders", ["rem-20261201-000000-1"], server)
    # Without a server the library half is SKIPPED, never guessed.
    assert not problem("rules", ["no-such-rule"])
    assert not problem("reminders", ["rem-20990101-000000-1"])


def test_a_disabled_cadence_carries_no_spec_to_translate():
    assert not problem("schedule", {"friendly": {"frequency": "disabled"}})
