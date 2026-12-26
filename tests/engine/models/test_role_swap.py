"""A run may drop itself to the cheap model and climb back with the `role_swap` side field. The
cheap model is the routine's own `tool_call`, else the instance's, and only one that differs from
what `main` runs; a swap that cannot be served says why and changes nothing (D185, D230)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from ctx_builders import make_ctx
from helpers import server_config, transcript_events
from rsched.config import EndpointConfig, ModelConfig
from rsched.endpoints import EndpointRegistry
from rsched.engine.actions import kindsurface, sidefields, validate
from rsched.engine.actions.actionschema import ACTION_SCHEMA
from rsched.engine.models import roleswap


def _loop(home, models: dict[str, str], *, system: str = "", system_cheap: str = ""):
    """A loop over a real context whose routine binds `models`, on an instance whose catalog holds
    Big and Cheap."""
    server = server_config(
        routines_home=home, system_model=system, system_tool_call_model=system_cheap,
        endpoints={"ep": EndpointConfig(name="ep", kind="openai", base_url="http://ep/v1")},
        models={name: ModelConfig(name=name, endpoint="ep", model=f"vendor/{name.lower()}")
                for name in ("Big", "Cheap")})
    return SimpleNamespace(ctx=make_ctx(home, server=server, models=models), messages=[])


def _land(loop, **fields) -> None:
    sidefields.land(loop, {"say": "x", "kind": "wait", **fields})


def _main(loop) -> str | None:
    return loop.ctx.routine.models.get("main")


# --- the field reaches the engine ----------------------------------------------------------

def test_the_field_survives_normalisation_and_projection():
    """The schema forbids undeclared fields, so one that any of these gates drops is a feature that
    silently does nothing."""
    assert ACTION_SCHEMA["properties"]["role_swap"]["enum"] == list(roleswap.POSITIONS)
    kept = validate.normalize_action(
        {"say": "x", "kind": "read_file", "path": "p", "role_swap": "cheap"})
    assert kept["role_swap"] == "cheap"
    projected = kindsurface.schema_for_kinds({"read_file", "finish"}, reminders=False)
    assert "role_swap" in projected["properties"]


@pytest.mark.parametrize("action", [
    {"kind": "read_file", "path": "p"}, {"kind": "finish", "status": "ok", "summary": "done"},
    {"kind": "wait"}], ids=lambda action: action["kind"])
def test_it_rides_every_kind(action):
    """A kind that did not know the field would reject it as a stray."""
    assert validate.validate_action({"say": "x", "role_swap": "cheap", **action}) == []


def test_a_value_that_is_not_a_position_is_corrected_naming_both():
    """The correction carries the answer, or the retry guesses again."""
    [problem] = validate.validate_action({"say": "x", "kind": "wait", "role_swap": "cheeep"})
    assert "cheap" in problem and "strong" in problem


# --- which model is the cheap one ----------------------------------------------------------

@pytest.mark.parametrize(("models", "system", "system_cheap", "cheap", "why"), [
    ({"main": "Big", "tool_call": "Cheap"}, "", "", "Cheap", ""),
    ({"main": "Big"}, "Big", "Cheap", "Cheap", ""),
    ({"main": "Big", "tool_call": "Big"}, "Other", "Cheap", "Cheap", ""),
    ({"main": "Big", "tool_call": "Other"}, "Other", "Cheap", "Other", ""),
    ({"main": "Big"}, "Big", "", None, roleswap.SAME),
    ({"main": "Big"}, "", "", None, roleswap.UNSET),
    ({"main": "Big", "tool_call": "Big"}, "Big", "", None, roleswap.SAME),
], ids=["its own", "the instance's", "its own equals main, so the instance's",
        "its own before the instance's", "none beside the system model", "none at all",
        "both equal main"])
def test_the_cheap_model_is_the_nearest_one_that_differs_from_main(
        tmp_path, models, system, system_cheap, cheap, why):
    """The two reasons there is none have opposite fixes, so they are told apart where the model is
    resolved (F886)."""
    ctx = _loop(tmp_path, models, system=system, system_cheap=system_cheap).ctx
    assert roleswap.cheap_model(ctx) == cheap
    assert roleswap.cheap_unservable(ctx) == why


def test_an_instance_default_equal_to_main_is_no_saving(tmp_path):
    """Announcing it as a swap would claim one."""
    loop = _loop(tmp_path, {"main": "Big"}, system="Big", system_cheap="Big")
    _land(loop, role_swap="cheap")
    assert _main(loop) == "Big"
    assert "now answered by" not in loop.messages[-1]["content"]


# --- the swap ------------------------------------------------------------------------------

def test_cheap_serves_main_and_strong_climbs_back(tmp_path):
    """`main` is what the swap overwrites, so where it came from is remembered. The note says how
    to get back: a run that cannot find its way stays cheap to its end."""
    loop = _loop(tmp_path, {"main": "Big", "tool_call": "Cheap"})
    _land(loop, role_swap="cheap")
    assert _main(loop) == "Cheap"
    assert "role_swap=strong" in loop.messages[-1]["content"]
    _land(loop, role_swap="strong")
    assert _main(loop) == "Big"


def test_a_routine_that_binds_no_main_climbs_back_to_the_instance_s(tmp_path):
    """There is no name to restore, so the override is removed and the role resolves as it did
    before the swap; naming no model would strand the run on the cheap one."""
    loop = _loop(tmp_path, {}, system="Big", system_cheap="Cheap")
    _land(loop, role_swap="cheap")
    assert _main(loop) == "Cheap"
    _land(loop, role_swap="strong")
    assert _main(loop) is None
    chain = EndpointRegistry(loop.ctx.server).for_model_chain(
        "main", loop.ctx.routine.models, {})
    assert chain[0][1].model == "vendor/big"


@pytest.mark.parametrize(("models", "said", "unsaid"), [
    ({"main": "Big"}, "configures no tool_call model", "same model as its main"),
    ({"main": "Big", "tool_call": "Big"}, "same model as its main",
     "configures no tool_call model"),
], ids=["unset", "equal"])
def test_a_swap_that_cannot_be_served_names_its_cause(tmp_path, models, said, unsaid):
    """Serving the system model silently would teach the run that swapping works, and the wrong
    cause is a false fact about its own configuration (R3295)."""
    loop = _loop(tmp_path, models)
    _land(loop, role_swap="cheap")
    assert _main(loop) == "Big"
    note = loop.messages[-1]["content"]
    assert "could not be served" in note and "Do not retry" in note
    assert said in note and unsaid not in note


def test_a_swap_is_announced_once_and_recorded(tmp_path):
    """An appended engine note, since the prompt is never rewritten, with the same words in the
    transcript for a resumed leg. Re-asserting `cheap` over a mechanical stretch adds nothing."""
    loop = _loop(tmp_path, {"main": "Big", "tool_call": "Cheap"})
    for _ in range(4):
        _land(loop, role_swap="cheap")
    [note] = loop.messages
    assert note["role"] == "user" and note["content"].startswith("ENGINE NOTE: ")
    assert "Cheap" in note["content"]
    [recorded] = [e["payload"] for e in transcript_events(loop.ctx.run_dir)
                  if e["type"] == "user_injection"]
    assert recorded["source"] == "engine" and recorded["text"] in note["content"]


def test_an_action_without_the_field_swaps_nothing_and_its_note_still_lands(tmp_path):
    """One landing call serves every side field."""
    loop = _loop(tmp_path, {"main": "Big", "tool_call": "Cheap"})
    _land(loop, note="keep me")
    assert _main(loop) == "Big" and loop.messages == []
    assert "keep me" in (loop.ctx.routine.dir / "state" / "notes.md").read_text(encoding="utf-8")
