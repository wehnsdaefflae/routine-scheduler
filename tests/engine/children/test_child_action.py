"""The `child` action: one kind for every child run, its scheduling in `mode`, and what the schema
and the validator say about the fields a mode does not take."""

from __future__ import annotations

import json

import pytest

from action_parse import parse_both_layers
from rsched.core.actionkinds import KINDS
from rsched.engine.actions import childfields
from rsched.engine.actions.actionschema import ACTION_SCHEMA
from rsched.engine.actions.schema import kindprose
from rsched.engine.actions.validate import KIND_FIELDS, validate_action
from rsched.engine.children import child


def test_modes_are_the_vocabulary():
    """Every mode has its noun and its short form, and no table names a mode that does not
    exist: a mode added to one and not the others is how the wording of two modes drifts
    apart."""
    assert set(child.MODE_NOUN) == {child.PARALLEL, child.SEQUENTIAL, child.BRANCH,
                                    child.OVERSIGHT}
    assert set(child.MODE_SHORT) == set(child.MODE_NOUN)
    assert (child.PARALLEL, child.SEQUENTIAL, child.BRANCH, child.OVERSIGHT) == (
        "parallel", "sequential", "branch", "oversight")


def test_mode_noun_never_leaks_a_raw_enum():
    """A mode is named to the model in words, an unknown one as a plain child run. An
    oversight run reads as SUPERVISING the run below it: its authority is inverted, and a
    worker must not think it acquired a helper."""
    assert child.mode_noun(child.PARALLEL) == "parallel child run"
    assert child.mode_noun(child.SEQUENTIAL) == "sequential child run"
    assert child.mode_noun(child.BRANCH) == "branched child conversation"
    assert child.mode_noun(child.OVERSIGHT) == "oversight run supervising the run below it"
    assert child.mode_noun("nonsense") == "child run"      # never the raw value


def test_the_child_kind_exists_with_its_mode_and_the_status_table_is_children():
    assert "child" in KINDS
    assert "children" in KINDS
    required, optional = KIND_FIELDS["child"]
    assert required == ("prompt",)
    assert "mode" in optional


def test_the_mode_enum_carries_both_schedulings_and_ask_users_two_values():
    """One JSON-schema property cannot hold two enums, so `mode` is shared — and a shared field
    must still offer every value its kinds take."""
    enum = ACTION_SCHEMA["properties"]["mode"]["enum"]
    assert set(childfields.MODES) <= set(enum)
    assert {"blocking", "deferred"} <= set(enum)


def test_a_parallel_child_is_the_default():
    assert childfields.mode_of({"kind": "child", "prompt": "x"}) == "parallel"
    assert childfields.mode_of({"kind": "child", "mode": "sequential"}) == "sequential"


def test_an_unknown_mode_is_refused_with_both_values_named():
    problems = childfields.mode_problems({"kind": "child", "mode": "background"})
    assert problems and "parallel" in problems[0] and "sequential" in problems[0]


def test_turns_on_a_parallel_child_is_corrected_rather_than_ignored():
    """A `turns` the engine ignores reads to the caller as a budget it set. Saying so is what
    turns a silent misunderstanding into one correction."""
    problems = childfields.mode_problems({"kind": "child", "turns": 8})
    assert problems and "sequential" in problems[0]
    assert not childfields.mode_problems({"kind": "child", "mode": "sequential", "turns": 8})


@pytest.mark.parametrize("mode", ["parallel", "sequential"])
def test_a_child_run_validates_in_either_mode(mode):
    """One kind for a child run: either mode passes both the schema and the validator
    unchanged."""
    action = {"say": "s", "kind": "child", "mode": mode, "prompt": "do x", "label": "step-1",
              "workflow": "general-task"}
    assert parse_both_layers(json.dumps(action)) == action


@pytest.mark.parametrize(("extra", "word"), [({"mode": "blocking"}, "parallel"),
                                              ({"turns": 8}, "sequential")])
def test_the_validator_refuses_a_mode_the_schema_admits(extra, word):
    """The schema's `mode` enum is the union of child's and ask_user's values, so a child
    asking for `blocking` — or budgeting a parallel child with `turns` — passes it; the
    action contract refuses both, with the sentence that teaches the call."""
    action = {"say": "s", "kind": "child", "prompt": "do x", **extra}
    assert any(word in p for p in validate_action(action))


def test_turns_budgets_a_sequential_child():
    action = {"say": "s", "kind": "child", "mode": "sequential", "prompt": "do step x",
              "label": "step-1", "workflow": "general-task", "turns": 8}
    assert parse_both_layers(json.dumps(action)) == action


def test_the_mode_is_taught_where_the_wire_carries_it():
    """The two schedulings are taught by the FIELD's own description, which every transport
    sends with the request. The kind bullet carries identity and conduct only, so neither
    repeats the other."""
    bullet = kindprose.kind_bullets(["child"])
    assert "child" in bullet
    described = str(ACTION_SCHEMA["properties"]["mode"]["description"])
    for word in ("parallel", "sequential"):
        assert word in described, f"the mode field does not teach {word!r}"
    assert "parallel" not in bullet, "the bullet recites what the wire already carries"
