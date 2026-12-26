"""A report addressed inside the run tree is a hook and has no ledger row. Its disposal fields cost
no turn: they are ignored, and the observation NAMES the ones that asked for something, so the run
is not left believing a row was settled (F859)."""

from __future__ import annotations

import pytest

from helpers import run_context
from rsched.config import ServerConfig
from rsched.engine.actions.validate import validate_action
from rsched.engine.children import runtree
from rsched.engine.observations.reports import report
from runtree_builders import TS, child_ctx, tree_loop


@pytest.mark.parametrize("target", ["parent", "child:ragapi-standup"])
@pytest.mark.parametrize("fields", [
    {"closes": True},
    {"answers": "R123"},
    {"settles": ["R1", "R2"]},
    {"supersedes": ["R7"]},
    {"closes": True, "answers": "R123"},
    {"answers": "not-an-id"},
])
def test_a_disposal_field_on_a_run_tree_message_costs_no_turn(target, fields):
    """Not even a malformed id is checked, since there is no row."""
    problems = validate_action({"say": "s", "kind": "report", "title": "answering the hand-back",
                                "target": target, "detail": "d", **fields})
    assert problems == [], problems


@pytest.mark.parametrize("fields", [
    {"target": "scheduler-builder", "closes": True},
    {"target": "scheduler-builder", "answers": "R9"},
    {"target": "scheduler-builder", "settles": ["R1"]},
    {"target": "scheduler-builder", "supersedes": ["R7"]},
    {"closes": True},
])
def test_no_single_disposal_field_is_refused_for_a_ledger_row_either(fields):
    """The grammar bites only where two fields contradict each other. A bare `closes` is corrected
    where the disposal is built, for a routine and for triage alike."""
    assert validate_action({"say": "s", "kind": "report", "title": "t", "detail": "d",
                            **fields}) == []


def _child_loop(make_routine, tmp_path, slug: str):
    d = make_routine(slug)
    parent = run_context(d, TS)
    parent.server = ServerConfig()
    parent.server.routines_home = tmp_path
    child = child_ctx(parent, n=1, label="F859")
    child.server = parent.server
    return tree_loop(child)


def test_the_observation_names_the_ledger_fields_it_ignored(make_routine, tmp_path):
    """By id, and with the target that would have disposed of them, so that the run can act on it."""
    loop = _child_loop(make_routine, tmp_path, "rtdisp")

    obs = runtree.send(loop, target="parent", title="answering", detail="why",
                       disposal={"answers": "R123", "settles": ["R1", "R2"]})
    line = report(obs)

    assert obs["delivered"] is True              # the hook went out: nothing was refused
    assert "R123" in line and "R1" in line
    assert "answers" in line and "settles" in line
    assert "no R id" in line or "not a ledger row" in line
    assert "target" in line


def test_a_closes_alone_is_not_worth_an_apology(make_routine, tmp_path):
    """It names no row, and a message that scolds every reply teaches runs not to reply."""
    loop = _child_loop(make_routine, tmp_path, "rtdisp2")

    obs = runtree.send(loop, target="parent", title="answering", detail="why",
                       disposal={"closes": True})
    line = report(obs)

    assert obs["delivered"] is True
    assert "R" not in line.replace("HOOK", "").replace("OBSERVATION", "") or "hk-" in line
    assert "ignored" not in line.lower()


def test_a_hook_with_no_disposal_keeps_the_wording_it_had(make_routine, tmp_path):
    """The hook's id and its addressee, and nothing that reads as a failed write: a child that took a
    delivered hook for one would send it twice."""
    loop = _child_loop(make_routine, tmp_path, "rtdisp3")

    obs = runtree.send(loop, target="parent", title="brief is wrong", detail="why")
    line = report(obs)

    assert obs["delivered"] is True
    assert obs["hook"] in line and "parent" in line
    assert "I/O error" not in line and "not filed" not in line
    assert "ignored" not in line.lower()
