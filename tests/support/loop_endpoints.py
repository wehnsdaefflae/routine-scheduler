"""Driving the engine loop with FAKE ENDPOINTS: the completions, the two fakes and the loop
builder that seven test modules share. Its own module rather than `tests/support/helpers.py` (307 of the
350 bar) or `tests/support/scripted_run.py` (which builds SCRIPTED runs — a different seam: these fakes
answer `complete()` call by call and carry no reply script), because a private helper of one test
file should not have a second owner, and six modules importing from `test_loop_referral` gave
these symbols exactly that.
"""

from __future__ import annotations

import json

from helpers import run_context
from rsched.config import ModelRef
from rsched.endpoints.base import Completion, EndpointError
from rsched.engine.loop.loop import EngineLoop
from rsched.runs.transcript import read_events
from scripted_run import TS, _server

REFUSAL = Completion(text="I'm sorry, but I can't help with that request.", parsed=None,
                     usage={"in": 1, "out": 1})
VERDICT_YES = Completion(text="", parsed={"refusal": True}, usage={"in": 1, "out": 1})
CLASSIFIER_REFUSAL = Completion(text="", stop_reason="refusal",
                                stop_details={"category": "bio"}, usage={"in": 1, "out": 1})


def _as_completion(item):
    """A dict becomes an ACTION: serialized as JSON text (parsed by the loop), so a
    scripted reply can be a valid turn action via conftest's helpers."""
    if isinstance(item, dict):
        return Completion(text=json.dumps(item), usage={"in": 1, "out": 1})
    return item


class _FakeEndpoint:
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


class _FakeRegistry:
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


def _loop(make_routine, registry, slug="ref") -> EngineLoop:
    d = make_routine(slug=slug)
    loop = EngineLoop(run_context(d, TS, server=_server(d), registry=registry),
                      "## Run flow", "instr")
    loop.messages = [{"role": "user", "content": "kickoff"}]
    return loop


def _refusal_events(loop):
    events, _ = read_events(loop.ctx.run_dir / "transcript.jsonl")
    return [e for e in events if e["type"] == "refusal"]
