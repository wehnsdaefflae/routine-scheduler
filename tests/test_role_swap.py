"""The RUN-CHOSEN ROLE SWAP (D185): a run drops itself to the cheap model and climbs back."""

from types import SimpleNamespace

from ctx_builders import make_ctx
from helpers import transcript_events
from rsched.engine.actions import kindsurface, sidefields, validate
from rsched.engine.actions.actionschema import ACTION_SCHEMA
from rsched.engine.models import roleswap


def _loop(models: dict[str, str], tmp_path):
    """A loop over a REAL context (F1063), carrying the two things the applier touches: the
    routine's models mapping and the message list `enginenote` appends to. The events list is
    read off the context's own transcript rather than from a recording stub."""
    ctx = make_ctx(tmp_path, models=models)
    return SimpleNamespace(ctx=ctx, messages=[]), ctx


# ---- 1. the field reaches the engine


def test_the_field_is_declared_and_survives_normalisation_and_projection():
    """ACTION_SCHEMA sets `additionalProperties: false`, so a field declared nowhere is
    stripped before any validator or applier runs: no error, no log line, a feature that
    silently does nothing. Three gates must each keep it.
    """
    assert ACTION_SCHEMA["properties"]["role_swap"]["enum"] == list(roleswap.POSITIONS)
    assert "role_swap" in validate.SIDE_FIELDS

    kept = validate.normalize_action(
        {"say": "x", "kind": "read_file", "path": "p", "role_swap": "cheap"})
    assert kept["role_swap"] == "cheap", "the normaliser dropped the side field"

    # …and the capability projection, which trims the schema to a workflow's kinds: a field
    # that is not universal is trimmed with the kinds that named it.
    projected = kindsurface.schema_for_kinds({"read_file", "finish"}, reminders=False)
    assert "role_swap" in projected["properties"]


def test_it_rides_a_kind_whose_own_fields_it_is_not():
    """A side field is defined by riding EVERY kind. `validate_action` builds its allowed-field
    set per kind, so a field missing from SIDE_FIELDS is rejected as a stray on every kind.
    """
    for kind, extra in (("read_file", {"path": "p"}),
                        ("finish", {"status": "ok", "summary": "done"}),
                        ("wait", {})):
        action = {"say": "x", "kind": kind, "role_swap": "cheap", **extra}
        assert validate.validate_action(action) == [], f"{kind} rejected the side field"


# ---- 2. the check that costs no turn


def test_a_value_that_is_not_a_position_is_corrected_not_executed():
    bad = {"say": "x", "kind": "wait", "role_swap": "cheeep"}
    problems = validate.validate_action(bad)
    assert problems, "a non-position was accepted"
    assert "cheap" in problems[0] and "strong" in problems[0], (
        "the correction must name the positions, or the retry spends another turn guessing")
    assert roleswap.field_problems({"say": "x", "kind": "wait"}) == []   # absent is fine


# ---- 3. the swap itself


def test_cheap_serves_main_from_the_routines_tool_call_model(tmp_path):
    """The mechanism is the one `switches.apply_model_switch` uses for the operator's console
    switch: assign `routine.models['main']`. `endpoints.for_model` re-resolves the role every
    turn, so the model, its window and its effort all self-correct at the next completion.
    """
    loop, _events = _loop({"main": "opus", "tool_call": "haiku"}, tmp_path)
    sidefields.land(loop, {"say": "x", "kind": "wait", "role_swap": "cheap"})
    assert loop.ctx.routine.models["main"] == "haiku"


def test_strong_climbs_back_to_the_model_the_routine_configured(tmp_path):
    """The climb-back is the half a naive implementation loses: `models['main']` is the thing
    being mutated, so the run must remember where it came from before the first swap.
    """
    loop, _events = _loop({"main": "opus", "tool_call": "haiku"}, tmp_path)
    sidefields.land(loop, {"say": "x", "kind": "wait", "role_swap": "cheap"})
    sidefields.land(loop, {"say": "x", "kind": "wait", "role_swap": "strong"})
    assert loop.ctx.routine.models["main"] == "opus"


def test_swapping_to_where_you_already_are_says_nothing(tmp_path):
    """A repeated swap is not an error — a run re-asserting `cheap` across several mechanical
    turns is exactly the intended use — but it must not append a note every time, or a long
    cheap stretch pays for the feature in prompt tokens.
    """
    loop, _events = _loop({"main": "opus", "tool_call": "haiku"}, tmp_path)
    for _ in range(4):
        sidefields.land(loop, {"say": "x", "kind": "wait", "role_swap": "cheap"})
    assert loop.ctx.routine.models["main"] == "haiku"
    assert len(loop.messages) == 1, "a repeated swap re-announced itself"


def test_an_action_without_the_field_changes_nothing(tmp_path):
    loop, _events = _loop({"main": "opus", "tool_call": "haiku"}, tmp_path)
    sidefields.land(loop, {"say": "x", "kind": "wait"})
    assert loop.ctx.routine.models["main"] == "opus"
    assert loop.messages == []


def test_a_routine_with_no_cheap_model_is_told_instead_of_silently_served(tmp_path):
    """`for_model` falls back to the server's system model for an unset role — which is not
    necessarily cheaper and is not what the run asked for. Serving that silently would teach
    the run that swapping works when it did not, so the run is told and the model is unchanged.
    """
    loop, _events = _loop({"main": "opus"}, tmp_path)
    sidefields.land(loop, {"say": "x", "kind": "wait", "role_swap": "cheap"})
    assert loop.ctx.routine.models["main"] == "opus"
    assert "could not be served" in loop.messages[-1]["content"]
    assert "Do not retry" in loop.messages[-1]["content"]
    assert "configures no tool_call model" in loop.messages[-1]["content"], (
        "the UNSET cause must say the role is unset — the fix is to set one")


# A None target has TWO causes and they have OPPOSITE fixes, so the note must name the one
# that fired. Until 0.525.4 it enumerated only the unset case, and the EQUAL case — 14 of 30
# routines on this instance, because the settings patterns ship `main` and `tool_call` as the
# same model — was told a false fact about its own configuration and then told not to retry
# (reported by config-optimizer via scheduler-builder, R3295/R3297/R3304). One test per cause,
# because the old wording was pinned nowhere and that is how it came to describe one case
# while firing on both.


def test_an_equal_pair_is_told_its_pair_is_equal_not_that_the_role_is_unset(tmp_path):
    loop, _events = _loop({"main": "opus", "tool_call": "opus"}, tmp_path)
    sidefields.land(loop, {"say": "x", "kind": "wait", "role_swap": "cheap"})
    note = loop.messages[-1]["content"]
    assert loop.ctx.routine.models["main"] == "opus"
    assert "could not be served" in note
    assert "same model as its main" in note, (
        "an equal pair was told the role is unset — a false fact about its own config")
    assert "configures no tool_call model" not in note


def test_the_two_causes_are_distinguishable_at_the_source(tmp_path):
    """The reason is resolved by one function, so a future note cannot drift from it: the
    applier asks `cheap_unservable` which cause fired rather than re-deriving it inline.
    """
    equal = make_ctx(tmp_path, models={"main": "opus", "tool_call": "opus"})
    unset = make_ctx(tmp_path, models={"main": "opus"})
    servable = make_ctx(tmp_path, models={"main": "opus", "tool_call": "haiku"})
    assert roleswap.cheap_unservable(equal) == roleswap.SAME
    assert roleswap.cheap_unservable(unset) == roleswap.UNSET
    assert roleswap.cheap_unservable(servable) == ""
    assert roleswap.cheap_model(equal) is None and roleswap.cheap_model(unset) is None
    assert roleswap.cheap_model(servable) == "haiku"


def test_a_degenerate_pair_falls_through_to_the_instance_cheap_model():
    """F886: a routine whose own `tool_call` equals its `main` has no cheap half of its own, so
    the swap serves the instance's tool-call default rather than returning the strong model —
    and only when that default equals `main` too is the pair reported SAME."""
    server = SimpleNamespace(system_model="sonnet", system_tool_call_model="haiku")
    degenerate = SimpleNamespace(server=server, configured_main=None, routine=SimpleNamespace(
        models={"main": "opus", "tool_call": "opus"}))
    assert roleswap.cheap_model(degenerate) == "haiku"
    assert roleswap.cheap_unservable(degenerate) == ""
    own = SimpleNamespace(server=server, configured_main=None, routine=SimpleNamespace(
        models={"main": "opus", "tool_call": "sonnet"}))
    assert roleswap.cheap_model(own) == "sonnet", "a routine's own distinct cheap model wins"
    same = SimpleNamespace(server=SimpleNamespace(system_model="opus", system_tool_call_model=""),
                           configured_main=None,
                           routine=SimpleNamespace(models={"main": "opus", "tool_call": "opus"}))
    assert roleswap.cheap_model(same) is None
    assert roleswap.cheap_unservable(same) == roleswap.SAME


# ---- 4. the run is told, and so is the transcript


def test_the_swap_is_announced_as_an_engine_note_and_recorded(tmp_path):
    """Auditability was a condition of the operator's choice. The swap reaches the model as an
    appended ENGINE NOTE (the prompt is immutable under the caching contract) and the same
    string is recorded, so a resumed leg replays what the model actually read.
    """
    loop, ctx = _loop({"main": "opus", "tool_call": "haiku"}, tmp_path)
    sidefields.land(loop, {"say": "x", "kind": "wait", "role_swap": "cheap"})

    assert loop.messages[-1]["role"] == "user"
    assert loop.messages[-1]["content"].startswith("ENGINE NOTE: ")
    assert "haiku" in loop.messages[-1]["content"]
    recorded = [e["payload"] for e in transcript_events(ctx.run_dir)
                if e["type"] == "user_injection"]
    assert recorded and recorded[-1]["source"] == "engine"
    assert recorded[-1]["text"] in loop.messages[-1]["content"]


def test_the_note_tells_the_run_how_to_get_back(tmp_path):
    """A run that cannot find its way back stays cheap for the rest of the run — the failure
    mode that makes the whole feature a net loss.
    """
    loop, _events = _loop({"main": "opus", "tool_call": "haiku"}, tmp_path)
    sidefields.land(loop, {"say": "x", "kind": "wait", "role_swap": "cheap"})
    assert "role_swap=strong" in loop.messages[-1]["content"]


def test_the_note_is_filed_by_the_same_landing_call(tmp_path):
    """`sidefields.land` replaced `notes.capture` at loop._land, so the note channel must still
    work — a side field's landing is one seam now, and a regression here is silent.
    """
    import rsched.engine.memory.notes as notes_mod

    seen: list[tuple] = []
    original = notes_mod.capture
    try:
        notes_mod.capture = lambda ctx, action: seen.append((ctx, action))
        loop, _events = _loop({"main": "opus", "tool_call": "haiku"}, tmp_path)
        sidefields.land(loop, {"say": "x", "kind": "wait", "note": "keep me"})
    finally:
        notes_mod.capture = original
    assert seen and seen[-1][1]["note"] == "keep me"
