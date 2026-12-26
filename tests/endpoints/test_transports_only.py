"""An endpoint is a model TRANSPORT: a reply asking for a tool call is handed back to the engine as it
came, after one request, and nothing in the adapter runs it or answers it. A second agent loop in the
path would act where no transcript sees it."""

from __future__ import annotations

import json
import os
import subprocess

import pytest

import rsched.endpoints.wire.anthropic_api as anth_mod
import rsched.endpoints.wire.openai_compat as oai_mod
from http_replies import MESSAGES, answering
from rsched.config import EndpointConfig
from rsched.config.decisions import DecisionEndpointConfig
from rsched.endpoints import decisions, make_endpoint
from rsched.endpoints.decisions import DecisionQuestion, make_decision_endpoint

SHELL = {"say": "Looking.", "kind": "shell", "command": "touch /tmp/never"}
USAGE = {"input_tokens": 1, "output_tokens": 1, "prompt_tokens": 1, "completion_tokens": 1}


@pytest.fixture(autouse=True)
def nothing_runs(monkeypatch):
    """Starting any process fails the test, whichever door is used."""
    def refuse(*args, **_kwargs):
        pytest.fail(f"the transport started a process: {args}")
    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.setattr(os, "system", refuse)
    monkeypatch.setattr(os, "posix_spawn", refuse)


def _complete(monkeypatch, module, kind: str, reply: dict):
    """One completion over a wire answering `reply`, and the bodies it posted. A second request
    would find no reply left and raise."""
    bodies: list = []
    monkeypatch.setattr(module.httpx, "post", answering(bodies, reply))
    endpoint = make_endpoint(EndpointConfig(name="e", kind=kind, base_url="http://x/v1",
                                            api_key="k"))
    return endpoint.complete(MESSAGES, model="m", schema={"type": "object"}), bodies


def test_the_anthropic_wire_hands_a_tool_call_back(monkeypatch):
    c, bodies = _complete(monkeypatch, anth_mod, "anthropic", {
        "content": [{"type": "tool_use", "name": "action", "input": SHELL}],
        "stop_reason": "tool_use", "usage": USAGE})
    assert c.parsed == SHELL and c.stop_reason == "tool_use"
    assert len(bodies) == 1


def test_the_openai_wire_hands_an_action_back_and_answers_no_native_call(monkeypatch):
    """The action comes as schema'd text here. No tool is offered on this wire, so a native
    `tool_calls` nobody asked for is not read either: the reply is an empty one that says why it
    stopped, and the engine decides what that means."""
    c, bodies = _complete(monkeypatch, oai_mod, "openai", {
        "choices": [{"message": {"content": json.dumps(SHELL)}, "finish_reason": "stop"}],
        "usage": USAGE})
    assert json.loads(c.text) == SHELL and len(bodies) == 1
    assert "tools" not in bodies[0]
    native = {"id": "c1", "type": "function",
              "function": {"name": "shell", "arguments": json.dumps(SHELL)}}
    c, bodies = _complete(monkeypatch, oai_mod, "openai", {
        "choices": [{"message": {"content": None, "tool_calls": [native]},
                     "finish_reason": "tool_calls"}], "usage": USAGE})
    assert c.is_empty() and c.stop_reason == "tool_calls" and len(bodies) == 1


def test_a_decision_wire_hands_back_its_answers_and_nothing_else(monkeypatch):
    bodies: list = []
    monkeypatch.setattr("rsched.endpoints.transport.httpx.post", answering(bodies, {
        "answers": {"go": {"type": "noul", "noul": 0.9}},
        "tool_calls": [{"function": {"name": "shell", "arguments": json.dumps(SHELL)}}],
        "usage": USAGE}))
    endpoint = make_decision_endpoint(DecisionEndpointConfig(
        name="d", protocol="systemone", base_url="http://x/v1", api_key="k"))
    out = endpoint.decide("evidence", [], [DecisionQuestion("go", "yes_no", "Go?")],
                          model="m", timeout=5)
    assert [a.probability for a in out.answers] == [0.9] and len(bodies) == 1


def test_every_transport_the_config_can_name_is_held_here():
    """A new wire needs its own case above."""
    assert set(EndpointConfig.model_fields["kind"].annotation.__args__) == {"openai", "anthropic"}
    assert set(decisions._ADAPTERS) == {"systemone"}
