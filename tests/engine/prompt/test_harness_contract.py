"""The HARNESS CONTRACT says what is true of THIS run: which kinds it holds and on what approval,
whether it may write its own recipe, where its task is, what its budgets are and what is left of
the child runs its tree shares, and which stores it shares with whom. The wording is
docs/prompt-anatomy.md's; what is held here is that each fact follows the run."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from prompt_loops import prompt_ctx
from rsched.core.paths import atomic_write_yaml, read_yaml
from rsched.engine.children.manager import ChildRuns
from rsched.engine.prompt.digest import state_digest
from rsched.engine.prompt.harness import harness_contract
from rsched.fleet.sharedstores import drain, stores_home
from rsched.permissions.grantpolicy import GrantPolicy


def _budget_line(text: str) -> str:
    return next(line for line in text.splitlines() if line.startswith("Budgets for this run:"))


def _bullets(text: str) -> str:
    """The `Action kinds:` part — where a kind is explained, apart from prose that names it."""
    return text.split("Action kinds:\n", 1)[1]


def test_the_contract_names_the_working_directory_and_the_roots_the_run_reaches(
        make_routine, tmp_path):
    """Relative paths resolve in the routine's own directory; a root beyond it is named only for a
    run that has one."""
    ctx = prompt_ctx(make_routine, tmp_path)
    assert f"Working directory: {ctx.routine.dir}." in harness_contract(ctx)
    assert "Additional readable roots" not in harness_contract(ctx)
    ctx.routine.fs_read_roots, ctx.routine.fs_write_roots = [tmp_path / "in"], [tmp_path / "out"]
    text = harness_contract(ctx)
    assert f"Additional readable roots: ['{tmp_path / 'in'}']" in text
    assert f"writable roots: ['{tmp_path / 'out'}']" in text


def test_a_reply_is_json_and_only_an_observation_makes_a_change_real(make_routine, tmp_path):
    """The two rules no schema can teach by itself: prose outside the object is not read, and a
    change drafted in thought is not a change until a result shows it."""
    text = harness_contract(prompt_ctx(make_routine, tmp_path))
    assert "each EXACTLY one JSON object" in text and "no prose outside the JSON" in text
    assert "has not happened until an observation shows it" in text


def test_only_the_kinds_a_run_may_emit_are_explained_to_it(make_routine, tmp_path):
    """The bullets are the same projection the enforced schema gets. Memory is a base kind, so it
    is explained with nothing granted at all; a gated kind is explained once it is held; and the
    prose says a run has a shell exactly when it has one."""
    ctx = prompt_ctx(make_routine, tmp_path)
    ctx.grants = GrantPolicy()
    base = harness_contract(ctx)
    assert "- memory_read / memory_write:" in _bullets(base)
    assert "- shell:" not in _bullets(base) and "`shell`" not in base
    assert "through a global util (the `util` action)" in base
    ctx.grants = GrantPolicy(actions=frozenset({"shell"}))
    held = harness_contract(ctx)
    assert "- shell:" in _bullets(held) and "`shell` escape hatch" in held


@pytest.mark.parametrize(("grants", "said", "unsaid"), [
    (GrantPolicy(), ["switched OFF", "the engine rejects write_util"],
     ["WRITE one", "needs the user's approval"]),
    (GrantPolicy(actions=frozenset({"write_util"}), confirm="creations"),
     ["WRITE one", "Creating a NEW util needs the user's approval", "is auto-approved"],
     ["the engine rejects write_util"]),
    (GrantPolicy(actions=frozenset({"write_util"}), confirm="always"),
     ["WRITE one", "Creating/revising a util needs the user's approval"],
     ["the engine rejects write_util", "auto-approved"]),
    (GrantPolicy(actions=frozenset({"write_util"}), confirm="never"),
     ["WRITE one"], ["the engine rejects write_util", "util needs the user's approval"]),
], ids=["not granted", "creations", "always", "never"])
def test_a_run_is_told_whether_it_may_write_utils_and_what_approval_that_takes(
        make_routine, tmp_path, grants, said, unsaid):
    """A run told the wrong half either never writes the util it may write, or spends a turn on a
    refusal."""
    ctx = prompt_ctx(make_routine, tmp_path)
    ctx.grants = grants
    text = harness_contract(ctx)
    for part in said:
        assert part in text, part
    for part in unsaid:
        assert part not in text, part


def test_a_run_is_told_the_truth_about_its_own_recipe(make_routine, tmp_path):
    """Sealed by default; writable for a run whose grants unlock it. A run told "READ-ONLY" obeys
    it, whatever its grants say (F165)."""
    ctx = prompt_ctx(make_routine, tmp_path)
    ctx.grants = GrantPolicy()
    sealed = harness_contract(ctx)
    assert "READ-ONLY to you" in sealed and "IS WRITABLE" not in sealed
    ctx.grants = GrantPolicy(recipe_unlocked=True)
    unlocked = harness_contract(ctx)
    assert "IS WRITABLE" in unlocked and "recipe-authoring permission" in unlocked
    assert "READ-ONLY to you" not in unlocked


def test_the_contract_says_where_this_run_s_task_is(make_routine, tmp_path):
    """A routine's task is its recipe, a child run's is its parent's brief, and a conversation's is
    the message that opened it (F91)."""
    ctx = prompt_ctx(make_routine, tmp_path)
    recipe, brief, message = ("your recipe is self-contained", "written by your parent",
                              "first message that opened this conversation")

    def told() -> list[str]:
        text = harness_contract(ctx)
        return [source for source in (recipe, brief, message) if source in text]

    assert told() == [recipe]
    ctx.depth = 1
    assert told() == [brief]
    ctx.depth = 0
    ctx.server.conversations_home = ctx.routine.dir.parent
    assert told() == [message]
    assert "A reply may take several turns" in harness_contract(ctx)


def test_the_budget_line_carries_this_run_s_numbers(make_routine, tmp_path):
    """The configured limits are rendered in, and a budget that is off reads "unlimited", never
    its `-1`."""
    ctx = prompt_ctx(make_routine, tmp_path)
    ctx.budgets.max_turns, ctx.budgets.max_wall_clock_min = 10, 45
    ctx.budgets.max_total_tokens, ctx.budgets.max_cost = 123_456, 2.5
    line = _budget_line(harness_contract(ctx))
    for part in ("10 turns", "45 minutes", "123456 total tokens", "a $2.5 notional-cost cap"):
        assert part in line, part
    ctx.budgets.max_turns = ctx.budgets.max_wall_clock_min = -1
    ctx.budgets.max_total_tokens = ctx.budgets.max_cost = -1
    line = _budget_line(harness_contract(ctx))
    for part in ("unlimited turns", "unlimited minutes", "unlimited total tokens"):
        assert part in line, part
    assert "-1" not in line and "notional-cost" not in line


@pytest.mark.parametrize(("depth", "limit", "used", "said"), [
    (0, 2, 0, "at most 8 child runs"),
    (1, 2, 3, "5 more child runs (8 shared across this run tree, 3 already started)"),
    (0, 2, 8, "no child runs left (all 8 shared across this run tree are spent)"),
    (2, 2, 3, "no child runs (depth limit reached)"),
    (0, 0, 0, "no child runs (depth limit reached)"),
])
def test_the_child_run_allowance_is_what_this_node_may_still_start(
        make_routine, tmp_path, depth, limit, used, said):
    """`max_child_runs` is a lifetime total for the whole run tree, so the line renders what is
    LEFT of it here, and it never offers a child that admission would refuse (D147)."""
    ctx = prompt_ctx(make_routine, tmp_path)
    ctx.depth, ctx.budgets.max_child_depth, ctx.budgets.max_child_runs = depth, limit, 8
    ctx.sub_counter[0] = used
    assert f"{said} (depth ≤ {limit})" in _budget_line(harness_contract(ctx))
    admitted = ChildRuns(SimpleNamespace(ctx=ctx))._cap_reason(noun="child-task") is None
    assert admitted is not said.startswith("no child runs")


def test_shared_store_notes_reach_the_prompt_and_drain_once(make_routine, tmp_path):
    """The contract names each shared store and who else shares it, because a channel a run does
    not know about does not exist; the digest carries what a sharer left, once. Composing the
    digest consumes nothing: boot drains and hands it what it read (F335)."""
    ctx = prompt_ctx(make_routine, tmp_path, slug="steward")
    home = ctx.server.routines_home = tmp_path / "routines"
    assert "SHARED STORES" not in harness_contract(ctx)
    store = stores_home(home) / "grp-fau"
    store.mkdir(parents=True)
    make_routine(slug="ingest")
    for slug in ("steward", "ingest"):
        cfg_path = home / slug / "routine.yaml"
        atomic_write_yaml(cfg_path, {**read_yaml(cfg_path, {}), "fs_write_roots": [str(store)]})
    ctx.routine.fs_write_roots = [store]
    contract = harness_contract(ctx)
    assert "SHARED STORES" in contract and str(store.resolve()) in contract
    assert "shared with ingest" in contract
    assert "write a note for it" in contract and "`report` when someone must ACT" in contract

    inbox = store / "notes" / "steward"      # a note is an ordinary file a sharer writes
    inbox.mkdir(parents=True, exist_ok=True)
    (inbox / "note-20260902-120000-aaaaaa.json").write_text(
        json.dumps({"from": "ingest", "ts": "2026-09-02T12:00:00+02:00",
                    "text": "staged the batch for you"}), encoding="utf-8")
    assert "NOTES FROM ROUTINES" not in state_digest(ctx.routine.dir, [], [])
    assert list(inbox.glob("note-*.json"))
    notes = drain(home, "steward", [store])
    digest = state_digest(ctx.routine.dir, [], [], store_notes=notes)
    assert "NOTES FROM ROUTINES YOU SHARE A STORE WITH" in digest
    assert "staged the batch for you" in digest
    assert drain(home, "steward", [store]) == []
