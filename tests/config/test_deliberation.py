"""The deliberation level — the user's knob over how much thinking lands on paper:
tuning.yaml loading (config = authority stays sealed; tuning = machine-tunable behavior,
recipe-classed), the per-level say contracts, and the mid-run control.json switch.
"""

from types import SimpleNamespace

import yaml

from helpers import run_context, server_config
from rsched.config import (
    DEFAULT_DELIBERATION,
    DELIBERATION_LEVELS,
    load_routine,
    load_tuning,
    write_tuning,
)
from rsched.config.base import DEFAULT_LADDER, DEFAULT_TURN_INTERVAL, MIN_OVERSIGHT_TURNS
from rsched.core.paths import atomic_write_json
from rsched.engine.files.write import do_edit_file, do_write_file
from rsched.engine.loop.run_context import RunContext
from rsched.engine.loop.switches import apply_deliberation_switch
from rsched.engine.oversight.ladder import ladder_settings
from rsched.engine.prompt import deliberation
from rsched.engine.prompt.harness import harness_contract
from rsched.permissions.grantpolicy import GrantPolicy
from rsched.runs.transcript import read_events


def _ctx(make_routine, tmp_path, **kwargs) -> RunContext:
    ctx = run_context(make_routine(**kwargs), "20260716-070000",
                      server=server_config(libraries_home=tmp_path / "libraries"))
    ctx.deliberation = ctx.routine.deliberation
    return ctx


# ---- tuning.yaml: the machine-tunable behavior file -------------------------------------


def test_config_reads_the_level_from_tuning_yaml(make_routine):
    d = make_routine(slug="delib-cfg")
    cfg, problems = load_routine(d)
    assert cfg.deliberation == DEFAULT_DELIBERATION   # no tuning.yaml → default
    assert not problems

    write_tuning(d, {"deliberation": "deliberate"})
    cfg, problems = load_routine(d)
    assert cfg.deliberation == "deliberate"
    assert not problems

    (d / "tuning.yaml").write_text("deliberation: verbose\nmystery: 1\n", encoding="utf-8")
    cfg, problems = load_routine(d)
    assert cfg.deliberation == DEFAULT_DELIBERATION   # bad value → reported, not applied
    assert any("unknown level" in p for p in problems)
    assert any("mystery" in p for p in problems)      # unknown tuning keys are reported


def test_the_ladders_two_machine_tunable_knobs_load_from_tuning(make_routine):
    """The turn interval and a rung's own turn cap live here and not in routine.yaml so a meta
    routine can raise them on measured evidence."""
    d = make_routine(slug="ladder-tuning")
    cfg, problems = load_routine(d)
    assert not problems and cfg.tuning == {}        # absent file: the formula's defaults apply

    write_tuning(d, {"ladder_turn_interval": 30, "oversight_turns": 12})
    cfg, problems = load_routine(d)
    assert not problems
    assert cfg.tuning["ladder_turn_interval"] == 30 and cfg.tuning["oversight_turns"] == 12


def test_a_nonsense_ladder_knob_is_reported_and_dropped(make_routine):
    d = make_routine(slug="ladder-tuning-bad")
    (d / "tuning.yaml").write_text("ladder_turn_interval: soon\noversight_turns: -3\n",
                                   encoding="utf-8")
    cfg, problems = load_routine(d)
    assert "ladder_turn_interval" not in cfg.tuning and "oversight_turns" not in cfg.tuning
    assert any("ladder_turn_interval" in p and "whole number" in p for p in problems), problems
    assert any("oversight_turns" in p for p in problems), problems


def test_a_tuning_key_nobody_defines_is_reported_and_changes_nothing(make_routine):
    """There is no alias for a renamed knob: `ladder_rung_height`, once the turn interval, is an
    unknown key, and the engine escalates at the default instead of honouring it."""
    d = make_routine(slug="ladder-tuning-old")
    (d / "tuning.yaml").write_text("ladder_rung_height: 7\n", encoding="utf-8")
    cfg, problems = load_routine(d)
    assert "ladder_rung_height" not in cfg.tuning
    assert any("ladder_rung_height" in p and "unknown tuning key" in p for p in problems), problems
    settings = ladder_settings(SimpleNamespace(routine=cfg))
    assert settings["turn_interval"] == DEFAULT_TURN_INTERVAL != 7


def test_a_routine_without_tuning_escalates_at_the_default_interval(make_routine):
    """The turn interval and the rung height are the ladder's whole cost model, so both numbers
    are held here, as the engine resolves them."""
    cfg, _ = load_routine(make_routine(slug="ladder-untuned"))
    settings = ladder_settings(SimpleNamespace(routine=cfg))
    assert settings["turn_interval"] == DEFAULT_TURN_INTERVAL == 50
    assert settings["rung_height"] == DEFAULT_LADDER["rung_height"] == 3
    assert settings["oversight_turns"] >= MIN_OVERSIGHT_TURNS


def test_routine_yaml_never_carries_deliberation(make_routine):
    """Canonical form: the key lives in tuning.yaml ONLY — a routine.yaml key is stale
    data, reported and ignored (never read)."""
    d = make_routine(slug="delib-stale")
    raw = yaml.safe_load((d / "routine.yaml").read_text(encoding="utf-8"))
    raw["deliberation"] = "think-on-paper"
    (d / "routine.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    cfg, problems = load_routine(d)
    assert cfg.deliberation == DEFAULT_DELIBERATION
    assert any("belongs in tuning.yaml" in p for p in problems)


def test_load_tuning_survives_broken_yaml(make_routine):
    d = make_routine(slug="delib-broken")
    (d / "tuning.yaml").write_text(":: not yaml ::", encoding="utf-8")
    values, problems = load_tuning(d)
    assert values == {}
    assert problems and "tuning.yaml" in problems[0]


# ---- the write boundary: tuning is recipe, config stays sealed --------------------------


def test_tuning_yaml_is_recipe_classed(make_routine, tmp_path):
    # own tuning.yaml: sealed for an ordinary run, open under recipe_unlocked
    locked = GrantPolicy()
    denial = locked.deny({"kind": "write_file", "path": "tuning.yaml", "content": "x"})
    assert denial and "recipe" in denial
    assert GrantPolicy(recipe_unlocked=True).deny(
        {"kind": "write_file", "path": "tuning.yaml", "content": "x"}) is None

    ctx = _ctx(make_routine, tmp_path, slug="plain-run")
    ctx.grants = GrantPolicy()
    obs = do_write_file({"path": str(ctx.routine.dir / "tuning.yaml"),
                         "content": "deliberation: terse\n"}, ctx)
    assert "recipe" in obs["error"]


def test_a_run_holding_the_recipe_tunes_a_target_through_tuning_yaml(make_routine, tmp_path):
    """A write root over the target plus `recipe_unlocked` is the whole of what tuning another
    routine takes: tuning.yaml is a recipe file, and the loader applies it."""
    target = make_routine(slug="delib-target")
    write_tuning(target, {"deliberation": "standard"})
    ctx = _ctx(make_routine, tmp_path, slug="improver-like")
    ctx.routine.fs_write_roots = [target.parent]
    ctx.grants = GrantPolicy(recipe_unlocked=True)
    obs = do_edit_file({"path": str(target / "tuning.yaml"),
                        "anchor": "deliberation: standard",
                        "replacement": "deliberation: deliberate"}, ctx)
    assert "error" not in obs, obs
    cfg, problems = load_routine(target)
    assert cfg.deliberation == "deliberate"
    assert not problems


def test_no_run_edits_routine_yaml_and_the_refusal_names_tuning(make_routine, tmp_path):
    """Config is the user's: no run edits routine.yaml, whatever it holds, and the refusal
    points at the file that carries the knobs."""
    target = make_routine(slug="delib-sealed")
    ctx = _ctx(make_routine, tmp_path, slug="improver-like2")
    ctx.routine.fs_write_roots = [target.parent]
    ctx.grants = GrantPolicy(recipe_unlocked=True)
    obs = do_edit_file({"path": str(target / "routine.yaml"),
                        "anchor": "enabled: true", "replacement": "enabled: false"}, ctx)
    assert "tuning.yaml" in obs["error"]              # the error teaches the right channel
    denial = GrantPolicy(recipe_unlocked=True).deny(
        {"kind": "write_file", "path": "routine.yaml", "content": "x"})
    assert denial and "tuning.yaml" in denial
    # a fresh instance has no such routine, so no refusal may name one
    assert "improver" not in obs["error"] + denial


# ---- the wording module ------------------------------------------------------------------


def test_levels_have_distinct_contracts_and_only_top_adds_the_standing_note():
    contracts = {deliberation.say_contract(lv) for lv in DELIBERATION_LEVELS}
    assert len(contracts) == 3          # think-on-paper shares the deliberate sentence
    assert deliberation.standing_note("think-on-paper").startswith("Deliberation is part")
    assert all(deliberation.standing_note(lv) == ""
               for lv in ("terse", "standard", "deliberate"))
    # the upper stops license knowledge beyond the run — the point of the knob
    assert "beyond this run" in deliberation.say_contract("deliberate")
    note = deliberation.switch_note("standard", "terse")
    assert "standard → terse" in note
    assert deliberation.say_contract("terse") in note
    # a switch INTO think-on-paper must carry the notes-file discipline too
    assert deliberation.standing_note("think-on-paper") in deliberation.switch_note(
        "standard", "think-on-paper")


def test_composer_words_the_contract_by_level(make_routine, tmp_path):
    ctx = _ctx(make_routine, tmp_path, slug="delib-composer")
    for level, marker in [("terse", "ONE terse clause"),
                          ("standard", "lead with what the last observation taught you"),
                          ("deliberate", "beyond this run"),
                          ("think-on-paper", "state/notes.md")]:
        ctx.deliberation = level
        assert marker in harness_contract(ctx), level


# ---- the mid-run switch (control.json → turn boundary) ------------------------------------


def test_control_switch_applies_once_and_notes_the_new_contract(make_routine, tmp_path):
    ctx = _ctx(make_routine, tmp_path, slug="delib-switch")
    loop = SimpleNamespace(ctx=ctx, messages=[], applied_signals={})
    atomic_write_json(ctx.root_run_dir / "control.json",
                      {"set_deliberation": {"level": "deliberate", "ts": "t1"}})
    apply_deliberation_switch(loop)
    assert ctx.deliberation == "deliberate"
    assert len(loop.messages) == 1
    assert deliberation.say_contract("deliberate") in loop.messages[0]["content"]
    events, _off = read_events(ctx.run_dir / "transcript.jsonl")
    assert any(e["type"] == "user_injection" and e["payload"].get("source") == "engine"
               for e in events)
    apply_deliberation_switch(loop)                   # same ts → edge-triggered no-op
    assert len(loop.messages) == 1

    atomic_write_json(ctx.root_run_dir / "control.json",
                      {"set_deliberation": {"level": "bogus", "ts": "t2"}})
    apply_deliberation_switch(loop)                   # unknown level → ignored, no note
    assert ctx.deliberation == "deliberate"
    assert len(loop.messages) == 1
