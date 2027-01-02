"""A run may set how hard it thinks with the `effort_swap` side field: down for turns it has
already decided, back up before one that has to work something out. `role_swap`'s sibling — that
one changes WHICH model answers, this one changes the effort the same model answers at (R4492,
approved by the operator 2026-12-26)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from ctx_builders import make_ctx
from helpers import server_config
from rsched.config import EFFORT_LEVELS, EndpointConfig, ModelConfig
from rsched.engine.actions import kindsurface, sidefields, validate
from rsched.engine.actions.actionschema import ACTION_SCHEMA
from rsched.engine.models import effortswap


def _loop(home, efforts: dict[str, str] | None = None):
    """A loop over a real context whose routine may already name an effort for `main`."""
    server = server_config(
        routines_home=home,
        endpoints={"ep": EndpointConfig(name="ep", kind="openai", base_url="http://ep/v1")},
        models={"Big": ModelConfig(name="Big", endpoint="ep", model="vendor/big")})
    ctx = make_ctx(home, server=server, models={"main": "Big"})
    ctx.routine.efforts.update(efforts or {})
    return SimpleNamespace(ctx=ctx, messages=[])


def _land(loop, **fields) -> None:
    sidefields.land(loop, {"say": "x", "kind": "wait", **fields})


def _effort(loop) -> str | None:
    return loop.ctx.routine.efforts.get("main")


# --- the field reaches the engine ----------------------------------------------------------

def test_the_field_survives_normalisation_and_projection():
    """The schema forbids undeclared fields, so one that any of these gates drops is a feature
    that silently does nothing — the trap `role_swap` is pinned against too."""
    assert ACTION_SCHEMA["properties"]["effort_swap"]["enum"] == list(EFFORT_LEVELS)
    kept = validate.normalize_action(
        {"say": "x", "kind": "read_file", "path": "p", "effort_swap": "low"})
    assert kept["effort_swap"] == "low"
    projected = kindsurface.schema_for_kinds({"read_file", "finish"}, reminders=False)
    assert "effort_swap" in projected["properties"]


@pytest.mark.parametrize("action", [
    {"kind": "read_file", "path": "p"}, {"kind": "finish", "status": "ok", "summary": "done"},
    {"kind": "wait"}], ids=lambda action: action["kind"])
def test_it_rides_every_kind(action):
    """A kind that did not know the field would reject it as a stray."""
    assert validate.validate_action({"say": "x", "effort_swap": "low", **action}) == []


def test_a_level_that_is_not_one_of_the_configured_ones_is_corrected_naming_them():
    """The correction carries the answer, or the retry guesses again."""
    [problem] = validate.validate_action({"say": "x", "kind": "wait", "effort_swap": "lowish"})
    assert all(level in problem for level in EFFORT_LEVELS)


def test_it_is_a_side_field_so_two_actions_differing_only_in_it_are_one_action(tmp_path):
    """It steers the next turn and is not an argument to this one: the repetition reading must
    see a run repeating itself through it."""
    assert "effort_swap" in sidefields.SIDE_FIELDS
    from rsched.engine.loop import repetition
    assert "effort_swap" in repetition._SIDE


# --- what it does ---------------------------------------------------------------------------

@pytest.mark.parametrize("level", list(EFFORT_LEVELS))
def test_every_configured_level_can_be_asked_for(tmp_path, level):
    """No level here is unservable: they are the operator's own vocabulary, which is why this
    swap never has to explain itself the way an unservable role swap does."""
    loop = _loop(tmp_path, {"main": "medium"} if level != "medium" else {"main": "low"})
    _land(loop, effort_swap=level)
    assert _effort(loop) == level


def test_the_run_is_told_which_level_answers_from_now_on(tmp_path):
    """A swap the run cannot see is a swap it cannot reason about — and the note is what tells it
    to raise the level again before the next deductive step."""
    loop = _loop(tmp_path, {"main": "high"})
    _land(loop, effort_swap="low")
    said = " ".join(message["content"] for message in loop.messages)
    assert "effort_swap=low" in said and "`low`" in said
    assert "work something out" in said


def test_a_level_already_in_force_changes_nothing_and_says_nothing(tmp_path):
    """A run repeating the field across a batch of actions must not fill its own notes."""
    loop = _loop(tmp_path, {"main": "low"})
    _land(loop, effort_swap="low")
    assert _effort(loop) == "low" and loop.messages == []


def test_an_action_without_the_field_leaves_the_effort_alone(tmp_path):
    loop = _loop(tmp_path, {"main": "high"})
    _land(loop)
    assert _effort(loop) == "high" and loop.messages == []


def test_a_routine_that_names_no_effort_gets_one_from_its_own_swap(tmp_path):
    """The field is the run's only way in: without it the level is the routine's config alone."""
    loop = _loop(tmp_path)
    assert effortswap.current(loop.ctx) == ""
    _land(loop, effort_swap="max")
    assert _effort(loop) == "max"


def test_the_swap_changes_the_effort_the_next_turn_resolves_at(tmp_path):
    """The whole mechanism: `for_model` re-reads `ctx.routine.efforts` every turn, so writing the
    level IS the swap. A field that moved nothing a resolution reads would deliver nothing."""
    loop = _loop(tmp_path, {"main": "high"})
    ctx = loop.ctx
    before = ctx.registry.for_model("main", ctx.routine.models, ctx.routine.efforts)[1]
    _land(loop, effort_swap="low")
    after = ctx.registry.for_model("main", ctx.routine.models, ctx.routine.efforts)[1]
    assert (before.effort, after.effort) == ("high", "low")
    assert before.model == after.model, "only the effort moves; the model is role_swap's job"


def test_the_per_turn_measurement_reads_the_level_the_swap_wrote(tmp_path):
    """Per-turn evidence is what makes the lever measurable at all, and the reading that carries
    it (`engine/loop/wrongturn.py`) takes `ctx.routine.efforts["main"]` — the very key the swap
    writes, so a swap is visible to it without any new plumbing."""
    loop = _loop(tmp_path, {"main": "high"})
    _land(loop, effort_swap="low")
    assert loop.ctx.routine.efforts.get("main") == "low" == effortswap.current(loop.ctx)
