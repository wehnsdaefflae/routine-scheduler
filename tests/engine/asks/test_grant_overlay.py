"""The run's grant overlay: it reaches the policy, the folders, the prompt and the recipe seal at
once, holds in a resumed leg of the same run, and is empty in a new one."""

from __future__ import annotations

from types import SimpleNamespace

from helpers import run_context, server_config
from request_loops import TS, reserve_discord
from rsched.core.paths import atomic_write_json
from rsched.engine.asks import grantoverlay
from rsched.engine.loop.runtime import run_routine
from rsched.engine.reminders.layer import ReminderState
from rsched.permissions.grantpolicy import GrantPolicy
from rsched.runs.transcript import read_events
from scripted_endpoint import finish
from scripted_run import scripted_server

POST = {"say": "post it", "kind": "util", "name": "discord", "args": ["send", "hi"]}


def _util_obs(run_dir):
    events = read_events(run_dir / "transcript.jsonl")[0]
    return [e["payload"] for e in events
            if e["type"] == "observation" and e["payload"].get("kind") == "util"]


def test_an_allow_now_holds_in_a_resumed_leg_of_the_same_run(make_routine, scripted):
    """Leg 1 consumes an allow-now for a reserved util; leg 2 RESUMES that run with no answer
    file left, and the util still dispatches instead of being denied."""
    d = make_routine(slug="overlayresume", budgets={"ask_timeout_min": 1})
    server = scripted_server(d)
    reserve_discord(server)
    atomic_write_json(d / "questions" / "pending" / "q-1.json",
                      {"qid": "q-1", "question": "May I post to Discord?", "options": [],
                       "asked": "20260728-070000", "mode": "deferred", "type": "request",
                       "request": ["util:discord"]})
    atomic_write_json(d / "inbox" / "answer-q-1.json",
                      {"qid": "q-1", "decision": "allow_now", "text": "allow now",
                       "source": "web"})
    scripted([POST, finish()])
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "ok"
    assert not list((d / "inbox").glob("answer-*.json"))       # consumed by leg 1

    scripted([POST, finish()])
    status, run_dir = run_routine(d, server, run_ts=TS, resume_from=TS)
    assert status == "ok"
    dispatched = [o for o in _util_obs(run_dir) if o.get("missing") is True]
    assert len(dispatched) == 2, _util_obs(run_dir)             # leg 2's call ran too


def test_a_new_run_starts_with_an_empty_overlay(tmp_path):
    """The file lives in the run's own dir: another run's dir has none, so nothing carries."""
    def ctx(run):
        return SimpleNamespace(run_dir=tmp_path / "runs" / run, granted_now=set(),
                               denied_now=set(), granted_once=set(), grant_args={})
    first = ctx("a")
    first.run_dir.mkdir(parents=True)
    first.granted_now |= {"fs-read:/refs", "util:discord"}
    first.denied_now.add("util:usenet")
    grantoverlay.save(first)

    again = ctx("a")
    grantoverlay.restore(again)
    assert again.granted_now == {"fs-read:/refs", "util:discord"}
    assert again.denied_now == {"util:usenet"}

    fresh = ctx("b")
    grantoverlay.restore(fresh)
    assert fresh.granted_now == set() and fresh.denied_now == set()


def test_a_spent_once_grant_stays_spent_across_legs(tmp_path):
    """Spending removes a once-grant from both sets before the save, so a resumed leg never
    sees it again; an unspent one comes back still once-armed."""
    run_dir = tmp_path / "runs" / "a"
    run_dir.mkdir(parents=True)
    ctx = SimpleNamespace(run_dir=run_dir, granted_now={"fs-read:/left"},
                          denied_now=set(), granted_once={"fs-read:/left"}, grant_args={})
    grantoverlay.save(ctx)
    back = SimpleNamespace(run_dir=run_dir, granted_now=set(), denied_now=set(),
                           granted_once=set(), grant_args={})
    grantoverlay.restore(back)
    assert back.granted_once == {"fs-read:/left"}
    back.granted_once.clear()
    back.granted_now.clear()                                    # the spend
    grantoverlay.save(back)
    again = SimpleNamespace(run_dir=run_dir, granted_now=set(), denied_now=set(),
                            granted_once=set(), grant_args={})
    grantoverlay.restore(again)
    assert again.granted_now == set() and again.granted_once == set()


def test_reserved_finish_schema_survives_a_drain_time_decision(tmp_path):
    """A decision bridged at the same boundary that spent the reserved finish turn must
    not un-narrow the finish-only grammar — the last turn stays a finish; the policy
    update itself still lands (resource consumers read it)."""
    from rsched.engine.asks.grantoverlay import rebuild_policy
    sentinel = {"narrowed": "finish-only"}
    ctx = SimpleNamespace(granted_now={"util:discord"}, denied_now=set(),
                          granted_once=set(), grant_args={}, run_dir=tmp_path)
    loop = SimpleNamespace(ctx=ctx, base_grants=GrantPolicy(), allowed_tools=None,
                           action_schema=sentinel, _finish_reserved=True,
                           reminders=ReminderState())
    rebuild_policy(loop)
    assert loop.action_schema is sentinel          # the narrowed grammar survived
    assert "discord" in loop.grants.utils          # the grant itself still landed
    loop._finish_reserved = False
    rebuild_policy(loop)
    assert loop.action_schema is not sentinel      # normal turns re-project as before


# ------------------------------------------------------------------ overlay reach


def test_run_context_effective_roots_carry_fs_grants(tmp_path):
    from rsched.config import ServerConfig
    from rsched.engine.budgets.ledger import Budgets
    from rsched.engine.loop.run_context import RunContext
    from rsched.runs.transcript import Transcript

    routine = SimpleNamespace(slug="r", dir=tmp_path / "r",
                              fs_read_roots=[tmp_path / "cfg-read"],
                              fs_write_roots=[])
    (tmp_path / "r").mkdir()
    ctx = RunContext(routine=routine, server=ServerConfig(), registry=None,
                     run_ts=TS, run_dir=tmp_path / "r" / "runs" / TS,
                     transcript=Transcript(tmp_path / "t.jsonl"),
                     budgets=Budgets(max_turns=1, max_wall_clock_min=1,
                                     max_total_tokens=1, max_child_runs=1,
                                     max_child_depth=1, ask_timeout_min=1))
    ctx.granted_now.update({f"fs-read:{tmp_path / 'granted-read'}",
                            f"fs-write:{tmp_path / 'granted-write'}",
                            "util:discord"})
    assert tmp_path / "cfg-read" in ctx.read_roots()
    assert tmp_path / "granted-read" in ctx.read_roots()
    assert tmp_path / "granted-write" in ctx.write_roots()
    assert all("discord" not in str(p) for p in ctx.write_roots())


def test_with_overlay_folds_capability_entities():
    g = GrantPolicy().with_overlay(
        {"action:shell", "util:discord", "runs:last", "secret:FOO_KEY"}, {"util:usenet"})
    assert g.allows_kind("shell")
    assert "discord" in g.utils
    assert g.run_history == "last"
    assert g.entity_state("secret:FOO_KEY") == "granted_now"
    assert g.entity_state("util:usenet") == "denied_now"
    # base+overlay, never stacked: re-applying over the ORIGINAL base drops old grants
    assert GrantPolicy().with_overlay(set(), set()).utils == frozenset()


def test_capabilities_digest_teaches_once_grants_and_tombstones(make_routine, tmp_path):
    from rsched.engine.prompt.capabilities import capabilities_digest

    d = make_routine(slug="digestr")
    server = server_config(libraries_home=tmp_path / "lib")
    ctx = run_context(d, TS, server=server)
    ctx.grants = GrantPolicy(gated_utils={"discord": ("messaging-discord",)},
                             denied=frozenset({"util:discord"})).with_overlay(
        {"fs-write:/tmp/granted"}, set())
    from rsched.utils import library
    library.ensure_library(server.libraries_home)
    digest = capabilities_digest(ctx)
    assert "Granted for THIS RUN only" in digest
    assert "fs-write:/tmp/granted" in digest


def test_capabilities_digest_names_write_rule_with_its_own_dial(make_routine, tmp_path):
    """Every emittable gated kind a run holds is named on the capabilities line — write_rule
    was not, so a routine holding only rule-authoring read "(none beyond the base kinds)", and
    nothing said which approval its writes would wait on."""
    from rsched.engine.prompt.capabilities import capabilities_digest
    from rsched.utils import library

    d = make_routine(slug="ruler")
    server = server_config(libraries_home=tmp_path / "lib")
    library.ensure_library(server.libraries_home)
    ctx = run_context(d, TS, server=server)
    ctx.grants = GrantPolicy(actions=frozenset({"write_rule"}), rule_confirm="creations")
    digest = capabilities_digest(ctx)
    assert "write_rule (author or revise a general rule" in digest
    assert "NEW rules need approval, revisions do not" in digest
    assert "none beyond the base kinds" not in digest


def test_a_mid_leg_write_recipe_grant_actually_unlocks_the_recipe():
    """The engine offers `action:write_recipe` for this run and says it is usable now, so the
    overlay unlocks the recipe itself and not only the action list (F498)."""
    base = GrantPolicy()
    assert not base.recipe_unlocked, "a routine without the capability starts sealed"

    granted = base.with_overlay({"action:write_recipe"}, set())
    assert granted.recipe_unlocked, (
        "a mid-leg action:write_recipe grant must unlock the recipe — the run was told it is "
        "usable now")

    # base+overlay, never stacked: the grant does not persist into a fresh overlay.
    assert not base.with_overlay(set(), set()).recipe_unlocked

    # A routine that HOLDS the capability keeps it when an unrelated grant lands.
    held = GrantPolicy(recipe_unlocked=True).with_overlay({"util:discord"}, set())
    assert held.recipe_unlocked


def test_a_mid_leg_write_recipe_grant_reaches_the_file_write_gate(make_routine, tmp_path):
    """The unlock is only real if the gate that refuses recipe writes sees it."""
    from rsched.engine.files.seals import write_gate

    d = make_routine(slug="recipewriter")
    server = server_config(libraries_home=tmp_path / "lib")
    ctx = run_context(d, TS, server=server)

    ctx.grants = GrantPolicy()
    sealed = write_gate(ctx, d / "main.md")
    assert sealed and "recipe-authoring" in sealed, sealed

    ctx.grants = GrantPolicy().with_overlay({"action:write_recipe"}, set())
    assert write_gate(ctx, d / "main.md") is None, (
        "after the grant the recipe write must be allowed, not refused again")
