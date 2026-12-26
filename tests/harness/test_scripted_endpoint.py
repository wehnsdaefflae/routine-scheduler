"""What `ScriptedEndpoint` promises the engine tests built on it: what each kind of script entry
answers, which call may take it, what a call records, and what an exhausted script does."""

from __future__ import annotations

import json

import pytest

from rsched.endpoints.base import Completion, EndpointError
from rsched.engine.actions import route
from rsched.engine.finish.recipeproposal import MARKER
from rsched.engine.loop import control, loop
from rsched.engine.models.refusal import CLASSIFY_SCHEMA
from scripted_endpoint import ScriptedEndpoint, ScriptedRegistry, finish, write_file

ACTION = write_file("state/a.txt")


def _ask(ep: ScriptedEndpoint, system: str = "system", **call):
    return ep.complete([{"role": "system", "content": system}], model="m", **call)


def test_a_dict_is_the_action_as_json_and_parsed_only_for_a_schema():
    ep = ScriptedEndpoint([ACTION, ACTION])
    plain, typed = _ask(ep), _ask(ep, schema={"type": "object"})
    assert json.loads(plain.text) == json.loads(typed.text) == ACTION
    assert plain.parsed is None
    assert typed.parsed == ACTION
    assert plain.usage == {"in": 10, "out": 5}


def test_text_and_completions_are_said_as_they_are():
    whole = Completion(text="", stop_reason="refusal", usage={"in": 1, "out": 0})
    ep = ScriptedEndpoint(["just words", whole])
    assert _ask(ep).text == "just words"
    assert _ask(ep) is whole


def test_an_exception_is_raised_and_a_callable_runs_first():
    seen = []

    def acting():
        seen.append("ran")
        return ACTION

    ep = ScriptedEndpoint([EndpointError("down"), acting])
    with pytest.raises(EndpointError, match="down"):
        _ask(ep)
    assert json.loads(_ask(ep).text) == ACTION
    assert seen == ["ran"]


def test_a_marked_entry_waits_for_the_call_it_names():
    """How one script answers a parent and its children: other calls pass over it."""
    ep = ScriptedEndpoint([("CHILD", "for the child"), "for anyone"])
    assert _ask(ep, "PARENT").text == "for anyone"
    assert _ask(ep, "this is the CHILD prompt").text == "for the child"


def test_an_exhausted_script_fails_the_call_and_names_how_many_there_were():
    ep = ScriptedEndpoint([ACTION])
    _ask(ep)
    with pytest.raises(AssertionError, match="scripted out of replies: 2 calls"):
        _ask(ep)


def test_a_call_is_recorded_with_what_it_was_given():
    ep = ScriptedEndpoint([ACTION])
    _ask(ep, "the prompt", effort="high", max_tokens=9, cacheable=False)
    assert ep.calls == [{"messages": [{"role": "system", "content": "the prompt"}], "model": "m",
                         "schema": None, "max_tokens": 9, "effort": "high", "cacheable": False}]


def test_the_refusal_classifier_is_answered_outside_the_script():
    """It rides the same endpoint on every free-text reply, so a script that had to answer it
    would be about the classifier."""
    ep = ScriptedEndpoint([ACTION])
    answer = _ask(ep, schema=CLASSIFY_SCHEMA)
    assert answer.parsed == {"refusal": False}
    assert answer.usage == {"in": 0, "out": 0}
    assert ep.calls == []
    assert len(ep.replies) == 1


def test_a_scripted_finish_carries_the_verdict_its_run_owes_once():
    silent = {"say": "s", "kind": "finish", "status": "ok", "summary": "done"}
    own = {**silent, "summary": f"done\n{MARKER} none — my own"}
    ep = ScriptedEndpoint([silent, ("system", silent), own])
    said = [json.loads(_ask(ep).text)["summary"] for _ in range(3)]
    assert [s.count(MARKER) for s in said] == [1, 1, 1]
    assert said[2] == own["summary"]
    assert MARKER in finish()["summary"]


def test_the_registry_resolves_every_name_to_the_endpoint_with_its_window():
    ep = ScriptedEndpoint([ACTION], multimodal=True)
    registry = ScriptedRegistry(ep)
    _endpoint, ref = registry.resolve("any-name")
    assert (ref.name, ref.multimodal, ref.context_tokens) == ("any-name", True, 200_000)
    assert len(registry.for_model_chain("main", {}, {})) == 1
    assert registry.for_uncensored({}, {}) is None


def test_the_scripted_fixture_speeds_up_every_reader_of_the_poll(scripted):
    """Both bind the constant under a name of their own; one left alone keeps every test that
    waits through it asleep at the production pace."""
    scripted([])
    assert loop.POLL_S < 0.1
    assert route.POLL_S < 0.1
    assert control.POLL_S == 2.0, "the production pace itself is not a test's to change"
