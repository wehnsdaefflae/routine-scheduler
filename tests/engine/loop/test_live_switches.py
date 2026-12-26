"""What a person changes on a run already under way: a model switch, taken at the next turn boundary
or by the first turn of a resumed leg, and a grant patch, which rebuilds the policy with everything
the run was built with."""

from __future__ import annotations

from types import SimpleNamespace

from helpers import run_context, transcript_events
from rsched.config import ModelConfig
from rsched.core.paths import atomic_write_json, read_json
from rsched.engine.loop.construct import build_base_policy
from rsched.engine.loop.loop import EngineLoop
from rsched.engine.loop.runtime import run_routine
from rsched.engine.loop.switches import _adopt, apply_model_switch
from rsched.runs.transcript import read_events
from scripted_endpoint import ScriptedRegistry, finish, write_file
from scripted_run import TS, scripted_server


def test_a_model_switch_is_applied_once_and_only_to_a_known_model(make_routine):
    """Edge-triggered on the switch's timestamp: re-read at every boundary, a switch must not undo
    a later change, and a name the catalog does not hold changes nothing."""
    d = make_routine(slug="sw")
    server = scripted_server(d)
    server.models = {"big": ModelConfig(name="big", endpoint="slow", model="big-id")}  # only name membership is checked
    ctx = run_context(d, TS, server=server)
    run_dir = ctx.run_dir
    loop = EngineLoop(ctx, "## Run flow", "instr")

    apply_model_switch(loop)                                  # no signal → no-op
    assert "main" not in ctx.routine.models
    atomic_write_json(run_dir / "control.json", {"switch_model": {"main": "big", "ts": "t1"}})
    apply_model_switch(loop)
    assert ctx.routine.models["main"] == "big"                # a catalog model NAME
    ctx.routine.models["main"] = "other"                      # same ts → not re-applied
    apply_model_switch(loop)
    assert ctx.routine.models["main"] == "other"
    atomic_write_json(run_dir / "control.json", {"switch_model": {
        "main": "ghost", "ts": "t2"}})                        # unknown catalog name ignored
    apply_model_switch(loop)
    assert ctx.routine.models["main"] == "other"
    atomic_write_json(run_dir / "control.json", {"switch_model": {
        "uncensored": "big", "ts": "t3"}})                    # honeypot role switches live too
    apply_model_switch(loop)
    assert ctx.routine.models["uncensored"] == "big"
    events, _ = read_events(run_dir / "transcript.jsonl")
    assert any(e["type"] == "user_injection" and "model switched" in e["payload"]["text"] for e in events)


def test_a_switch_armed_on_a_dead_run_serves_the_resumed_legs_first_turn(make_routine, scripted,
                                                                         monkeypatch):
    """The model each COMPLETION asked for is read where a turn resolves its chain. A leg's boot
    resolves the chain once as well, before any boundary, so the completions are the tail."""
    asked: list[str | None] = []
    chain = ScriptedRegistry.for_model_chain
    monkeypatch.setattr(ScriptedRegistry, "for_model_chain", lambda self, kind, models, efforts: (
        asked.append((models or {}).get(kind)), chain(self, kind, models, efforts))[1])
    d = make_routine(slug="deadswitch")
    server = scripted_server(d)
    server.models = {"big": ModelConfig(name="big", endpoint="scripted", model="big-id")}
    scripted([write_file("state/a.txt"), finish("failed", "died on its model")])
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "failed"
    assert asked and "big" not in asked

    # what the console writes on a terminal run (web/runs/control.switch_model)
    armed = "2026-11-05T01:05:00"
    atomic_write_json(run_dir / "control.json", {"switch_model": {"main": "big", "ts": armed}})
    asked.clear()
    scripted([write_file("state/b.txt"), finish("ok", "resumed on the new model")])
    status, _ = run_routine(d, server, run_ts=TS, resume_from=TS)
    assert status == "ok"
    assert asked[-2:] == ["big", "big"], asked
    assert "big" not in asked[:-2], asked
    assert any("model switched mid-run: main → big" in e["payload"].get("text", "")
               for e in transcript_events(run_dir) if e["type"] == "user_injection")
    assert read_json(run_dir / "control-applied.json")["switch_model"] == armed


def _grants_loop(tmp_path, *, depth=0, unlocked=False, admin=False):
    ctx = SimpleNamespace(
        server=SimpleNamespace(permissions_home=tmp_path / "permissions"),
        routine=SimpleNamespace(permissions=[], capabilities={}, grants={}, dir=tmp_path),
        run_ts="20260708-070000", depth=depth, granted_now=set(), denied_now=set(),
        granted_once=set(), grants=None)
    loop = SimpleNamespace(ctx=ctx, admin_leg=admin, _recipe_unlocked=unlocked,
                           base_grants=None, grants=None, messages=[])
    build_base_policy(loop, {})
    return loop


def test_a_live_grants_patch_keeps_the_recipe_unlock_and_the_admin_leg(tmp_path):
    loop = _grants_loop(tmp_path, unlocked=True, admin=True)
    assert loop.base_grants.recipe_unlocked and loop.base_grants.admin

    built = loop.base_grants
    _adopt(loop, "grants", {"some-entity": {"decision": "deny"}})

    assert loop.base_grants is not built, "the patch reaches the policy this run is gated by"
    assert loop.base_grants.recipe_unlocked, "a grant click must not re-lock the recipe"
    assert loop.base_grants.admin, "…nor demote an admin conversation leg"
    assert loop.ctx.routine.grants == {"some-entity": {"decision": "deny"}}


def test_a_live_grants_patch_keeps_a_child_scoped_as_a_child(tmp_path):
    loop = _grants_loop(tmp_path, depth=1)
    assert loop.base_grants.is_child and loop.base_grants.run_history == "none"

    _adopt(loop, "grants", {})

    assert loop.base_grants.is_child, "a child must not inherit the routine's denial wording"
    assert loop.base_grants.run_history == "none"
