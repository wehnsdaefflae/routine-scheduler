"""Driving the engine loop with FAKE ENDPOINTS: canned completions, a fake endpoint and registry,
and a loop built over them. The other seam from `scripted_run`: nothing here runs a routine to
its end, a test drives `complete()` through the loop call by call.
"""

from __future__ import annotations

import json

from helpers import run_context
from rsched.config import ModelRef
from rsched.endpoints.base import Completion, EndpointError
from rsched.engine.loop.loop import EngineLoop
from rsched.runs.transcript import read_events
from scripted_run import TS, scripted_server

REFUSAL = Completion(text="I'm sorry, but I can't help with that request.", parsed=None,
                     usage={"in": 1, "out": 1})
VERDICT_YES = Completion(text="", parsed={"refusal": True}, usage={"in": 1, "out": 1})
CLASSIFIER_REFUSAL = Completion(text="", stop_reason="refusal",
                                stop_details={"category": "bio"}, usage={"in": 1, "out": 1})


def _as_completion(item):
    """A dict becomes an ACTION: serialized as JSON text (parsed by the loop), so a
    reply can be one of `scripted_endpoint`'s action builders."""
    if isinstance(item, dict):
        return Completion(text=json.dumps(item), usage={"in": 1, "out": 1})
    return item


class FakeEndpoint:
    """Answers its `completions` in order and then the LAST one for ever; an EndpointError among
    them is raised. `prompts` holds the last message of every call."""

    context_tokens = 1_000_000

    def __init__(self, completions):
        self._completions = [_as_completion(c) for c in completions]
        self.prompts: list[str] = []

    @property
    def calls(self) -> int:
        return len(self.prompts)

    def complete(self, messages, **kw):
        self.prompts.append(messages[-1]["content"])
        c = self._completions[min(len(self.prompts) - 1, len(self._completions) - 1)]
        if isinstance(c, EndpointError):
            raise c
        return c


class FakeRegistry:
    """main serves the loop turns, tool the classify subcalls, unc the takeover model.
    `main_name` keeps each test's failover cooldown entries distinct (the registry is
    process-global)."""

    def __init__(self, main_ep, unc_ep=None, tool_ep=None, main_name="main-ep"):
        self.main_ep, self.unc_ep = main_ep, unc_ep
        self.tool_ep = tool_ep if tool_ep is not None else main_ep
        self.main_name = main_name

    def for_model(self, kind, models, efforts):
        if kind == "tool_call":
            return self.tool_ep, ModelRef("tool-ep", "tool-model")
        return self.main_ep, ModelRef(self.main_name, "main-model")

    def for_model_chain(self, kind, models, efforts):
        return [(self.main_ep, ModelRef(self.main_name, "main-model"))]

    def for_uncensored(self, models, efforts):
        if self.unc_ep is None:
            return None
        return self.unc_ep, ModelRef("unc-ep", "unc-model", name="uncensored-model")


def fake_loop(make_routine, registry, slug="ref") -> EngineLoop:
    """A real EngineLoop over `registry`, one kickoff message into its conversation."""
    d = make_routine(slug=slug)
    loop = EngineLoop(run_context(d, TS, server=scripted_server(d), registry=registry),
                      "## Run flow", "instr")
    loop.messages = [{"role": "user", "content": "kickoff"}]
    return loop


def refusal_events(loop):
    events, _ = read_events(loop.ctx.run_dir / "transcript.jsonl")
    return [e for e in events if e["type"] == "refusal"]


# The names these builders had; an importer still using one moves to the name on the right.
_FakeEndpoint = FakeEndpoint
_FakeRegistry = FakeRegistry
_loop = fake_loop
_refusal_events = refusal_events
