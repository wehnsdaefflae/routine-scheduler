"""A proposed change of capabilities is judged against the permissions its target holds, which floor
them: one the floor would undo is refused, since the apply would report success and change nothing."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import yaml

from helpers import routine_yaml, server_for, transcript_events
from rsched.engine.loop.runtime import run_routine
from rsched.settings.config_bridge import resolve
from rsched.settings.config_values import capability_removal, capability_value
from scripted_endpoint import finish

DOCS = {"util-authoring": "  actions: [write_util]", "recipe-authoring": "  actions: [write_recipe]",
        "messaging": "  utils: [signal:send]"}


@pytest.fixture
def ctx(make_routine):
    """A run of `asker`, beside a library of the permissions above. Configure a routine with
    `ctx.routine(slug, permissions, capabilities)`."""
    asker = make_routine(slug="asker")
    server = server_for(asker)
    server.permissions_home.mkdir(parents=True, exist_ok=True)
    for slug, requires in DOCS.items():
        (server.permissions_home / f"{slug}.md").write_text(
            f"---\ntags: [a, b, c]\nrequires:\n{requires}\n---\n"
            f"# permission: {slug} — for tests\n\nbody\n", encoding="utf-8")

    def configure(slug: str, permissions: list[str], capabilities: dict) -> None:
        d = asker if slug == "asker" else make_routine(slug=slug)
        raw = {**routine_yaml(d), "permissions": permissions, "capabilities": capabilities}
        (d / "routine.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    return SimpleNamespace(server=server, root_routine_dir=asker, depth=0, configure=configure,
                           routine=SimpleNamespace(slug="asker", dir=asker))


def _problem(ctx, patch: dict | None) -> str:
    return resolve(ctx, patch)[1]


def test_a_capability_no_held_permission_carries_is_refused(ctx):
    """The refusal says what the target holds, which permission would carry it, and why silence
    would be the harm. Proposed together with that permission it passes."""
    ctx.configure("target", ["util-authoring"], {"actions": ["write_util"]})
    wanted = {"capabilities": {"actions": ["write_util", "write_recipe"]}}
    why = _problem(ctx, {"routine": "target", **wanted})
    assert [part for part in ("write_recipe", "floored away", "util-authoring",
                              "recipe-authoring", "report success") if part not in why] == []
    assert _problem(ctx, {"routine": "target", **wanted,
                          "permissions": ["util-authoring", "recipe-authoring"]}) == ""


def test_a_util_is_judged_by_the_permission_that_reserves_it(ctx):
    ctx.configure("asker", ["util-authoring"], {"actions": ["write_util"]})
    patch = {"capabilities": {"actions": ["write_util"], "utils": ["signal:send"]}}
    why = _problem(ctx, dict(patch))
    assert "signal:send" in why and "messaging" in why
    assert _problem(ctx, {**patch, "permissions": ["util-authoring", "messaging"]}) == ""


@pytest.mark.parametrize("patch", [
    None, {}, {"budgets": {"max_turns": 9}},
    {"capabilities": {"actions": ["write_util"]}},
    # the settings need no permission behind them
    {"capabilities": {"actions": ["write_util"], "runs": "all", "confirm": "never"}},
])
def test_what_the_floor_keeps_is_never_refused(ctx, patch):
    ctx.configure("asker", ["util-authoring"], {"actions": ["write_util"]})
    assert _problem(ctx, patch) == ""


def test_a_list_where_the_mapping_belongs_is_no_question_for_the_floor(ctx):
    """The patch model refuses it, and neither check here may crash on it first."""
    assert "valid dictionary" in _problem(ctx, {"capabilities": ["write_util"]})


@pytest.mark.parametrize("check", [capability_value, capability_removal])
def test_a_target_with_no_config_to_read_is_no_question_for_the_floor(ctx, check):
    """What it holds cannot be known, and the routine it names is judged elsewhere."""
    assert check(ctx, {"capabilities": {"actions": ["write_util"]}}, "nosuch") == ""


def test_dropping_a_capability_a_held_permission_carries_is_refused(ctx):
    """The floor would raise it straight back. Dropping the permission is what removes it."""
    both = {"actions": ["write_recipe", "write_util"], "config_confirm": "own_fields"}
    ctx.configure("asker", ["recipe-authoring", "util-authoring"], both)
    why = _problem(ctx, {"capabilities": {**both, "actions": ["write_util"]}})
    assert "dropping 'write_recipe' does nothing" in why and "'recipe-authoring'" in why
    assert """{"permissions": ['util-authoring']}""" in why
    assert _problem(ctx, {"permissions": ["util-authoring"]}) == ""


def test_a_setting_left_out_is_refused_as_a_silent_reset(ctx):
    """The mapping replaces the stored one. Naming the value, or the reset, makes it a proposal."""
    actions = ["write_recipe", "write_util"]
    ctx.configure("asker", ["recipe-authoring", "util-authoring"],
                  {"actions": actions, "config_confirm": "own_fields"})
    why = _problem(ctx, {"capabilities": {"actions": actions}})
    assert "omits 'config_confirm'" in why and "'own_fields'" in why and "'always'" in why
    for value in ("own_fields", "always"):
        assert _problem(ctx, {"capabilities": {"actions": actions,
                                               "config_confirm": value}}) == ""


@pytest.mark.parametrize(("patch", "says"), [
    ({"schedule": {"friendly": {"frequency": "every_n_minutes", "minutes": 15}}},
     ("every_n_minutes", "hourly")),
    ({"budgets": {"max_turns": 600, "max_minutes": 900}}, ("max_minutes", "max_wall_clock_min")),
])
def test_a_refused_change_is_told_to_the_run_and_never_becomes_a_card(
        make_routine, scripted, patch, says):
    """On the turn that files it, while the run can still correct it."""
    d = make_routine(slug="asker")
    scripted([{"say": "ask", "kind": "ask_user", "mode": "deferred", "question": "Change it?",
               "config_patch": patch}, finish()])
    status, run_dir = run_routine(d, server_for(d), run_ts="20261106-020000")
    assert status == "ok"
    assert not list((d / "questions" / "pending").glob("*.json"))
    (error,) = [e["payload"]["error"] for e in transcript_events(run_dir)
                if e["type"] == "observation" and e["payload"].get("error")]
    assert [part for part in says if part not in error] == []
