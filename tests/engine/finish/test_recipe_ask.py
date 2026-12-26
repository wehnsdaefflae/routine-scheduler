"""Every finishing run of a routine with a recipe is ASKED whether that recipe should change, and a
finish that does not say is set aside once for it. The ask is the engine's because a recipe cannot
ask it of itself."""

from __future__ import annotations

import json

import pytest

from helpers import prompt_text, run_context, server_config
from rsched.engine.actions.validate import KIND_FIELDS
from rsched.engine.finish import recipeproposal
from rsched.engine.loop.runtime import run_routine
from rsched.engine.prompt.harness import harness_contract
from rsched.permissions.grantpolicy import GrantPolicy
from scripted_endpoint import finish
from scripted_run import TS, probe, run_scripted, scripted_server

ASK = "RECIPE REVISIONS:"

#: A finish that says nothing of the recipe. As TEXT, because the scripted endpoint adds a verdict
#: to a finish given as an action.
SILENT = json.dumps({"say": "Finishing.", "kind": "finish", "status": "ok",
                     "summary": "shipped two fixes"})


def _ctx(make_routine, tmp_path, **fields):
    return run_context(make_routine(slug="asked"), TS,
                       server=server_config(libraries_home=tmp_path / "libraries"), **fields)


def test_a_finishing_run_is_asked_and_held_once_for_the_verdict(make_routine, scripted):
    """Silence is the one answer the record cannot read, so it defers the finish; a second finish
    without a verdict stands, or the rung could trap a run."""
    _d, ep, status, _run_dir, events = run_scripted(make_routine, scripted,
                                                    [probe(), SILENT, SILENT])
    assert status == "ok"
    assert ASK in str(ep.calls[0]["messages"][0]["content"])
    asked = [e["payload"] for e in events if e["type"] == "observation"
             and e["payload"].get("recipe_verdict")]
    assert len(asked) == 1
    assert recipeproposal.MARKER in asked[0]["message"] and asked[0]["message"] in prompt_text(ep)


@pytest.mark.parametrize("verdict", ["none — the recipe served this run as written.",
                                     "main.md — name the ledger before the sweep."])
def test_either_answer_lets_the_finish_stand(make_routine, scripted, verdict):
    summary = f"shipped two fixes\n{recipeproposal.MARKER} {verdict}"
    _d, ep, status, _run_dir, _events = run_scripted(
        make_routine, scripted, [probe(), {**finish(), "summary": summary}])
    assert status == "ok" and len(ep.calls) == 2


def test_the_ask_rides_the_digest_and_not_the_contract_sent_every_turn(make_routine, tmp_path):
    """And the answer rides the summary: a finish field of its own would grow that contract too."""
    assert ASK not in harness_contract(_ctx(make_routine, tmp_path),
                                       kinds=["read_file", "finish"])
    assert KIND_FIELDS["finish"] == (("status", "summary"),
                                     ("accounting", "reply_to", "final", "attention"))


def test_a_run_that_may_write_its_recipe_is_told_to_make_the_edit():
    """Told to PROPOSE a change it may simply make, a run routes around its own capability; told to
    EDIT what the engine will refuse, it obeys a falsehood. Both owe the marked line."""
    locked = recipeproposal.digest_ask(unlocked=False)
    unlocked = recipeproposal.digest_ask(unlocked=True)
    assert "IS writable to you this run" in unlocked and "Decisions page" not in unlocked
    assert "no recipe-writing capability" in locked and "Decisions page" in locked
    assert all(f"{recipeproposal.MARKER} none" in ask for ask in (locked, unlocked))


@pytest.mark.parametrize(("kind", "asked"), [
    ("a-routine-run", True), ("a-run-that-may-write-its-recipe", True), ("a-child", False),
    ("a-conversation", False), ("a-background-task", False)])
def test_only_a_run_with_a_recipe_of_its_own_is_asked(make_routine, tmp_path, kind, asked):
    """A conversation runs the shared converse pattern, a child its parent's brief and a background
    task a brief somebody typed; none of them holds a document a proposal could edit."""
    fields = {"a-child": {"depth": 1},
              "a-run-that-may-write-its-recipe": {"grants": GrantPolicy(recipe_unlocked=True)}}
    ctx = _ctx(make_routine, tmp_path, **fields.get(kind, {}))
    home = {"a-conversation": "conversations_home", "a-background-task": "background_home"}
    if kind in home:
        setattr(ctx.server, home[kind], ctx.routine.dir.parent)
    assert recipeproposal.asks_for_revisions(ctx) is asked


def test_a_conversation_is_neither_asked_nor_held(make_routine, scripted):
    d = make_routine(slug="conv-1")
    server = scripted_server(d)
    server.conversations_home = d.parent
    ep = scripted([probe(), SILENT])
    assert run_routine(d, server, run_ts=TS)[0] == "ok"
    assert ASK not in prompt_text(ep) and len(ep.calls) == 2
