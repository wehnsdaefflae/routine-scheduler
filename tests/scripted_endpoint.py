"""The scripted engine harness: an endpoint that answers from a reply SCRIPT (matched on a
marker in the system prompt, or in order), the registry that resolves every model to it, the
one-phase workflow a scripted routine runs, and the action builders the scripts are written in.

A scripted FINISH carries the recipe VERDICT its run owes: the finish gate's `recipe_verdict`
rung defers a finish whose summary never answers D200's ask, which every routine run's FINISH
block carries, and the endpoint is a fake MODEL reading that same prompt — so it answers the ask
the way a complying run does, once, here. A test ABOUT the rung scripts its silent finish as a
`Completion`, which the endpoint returns verbatim.
"""

from __future__ import annotations

import json
import threading

from rsched.config import ModelRef, ServerConfig
from rsched.endpoints import EndpointRegistry
from rsched.endpoints.base import Completion
from rsched.engine.finish.recipeproposal import MARKER

WORKFLOW_MD = """---
materialized_from: {slug: test-flow, commit: abc123, version: 1}
adapted: 2026-07-08
---

## Run flow
1. Do what the instruction says, with as few actions as possible.
2. Record anything durable, then finish.

## Phases
- **only** — single phase.

## Completion criteria
- The instruction is fulfilled and a finish summary is written.
"""


class ScriptedEndpoint:
    def __init__(self, replies: list, multimodal: bool = False):
        self.replies = [verdicted(r) for r in replies]   # D200's ask, answered
        self.calls: list[dict] = []
        self.lock = threading.Lock()
        self.name = "scripted"
        self.context_tokens = 200_000
        # the resolved model's multimodal flag flows in via supports_media(multimodal=…); this
        # per-instance flag is what ScriptedRegistry.resolve puts on the ModelRef it carries.
        self.multimodal = multimodal

    def supports_media(self, media_type, *, multimodal, audio=False, video=False):
        from rsched.endpoints.media_types import supports_media_type
        return supports_media_type(media_type, multimodal=multimodal, pdf=True, audio=audio, video=video)

    def complete(self, messages, *, model, schema=None, effort=None, max_tokens=None,
                 timeout=600, temperature=None, cacheable=True):
        from rsched.engine.models import refusal as _refusal
        if schema is _refusal.CLASSIFY_SCHEMA:
            # The refusal classifier (engine/models/refusal.py) rides the same endpoint on EVERY
            # free-text reply and finish summary: answer it OUT-OF-BAND ("not a refusal"),
            # consuming no scripted reply, recording no call and billing ZERO usage, so
            # scripted turn sequences and their usage stay exactly as written. Refusal-
            # behaviour tests use their own fakes.
            parsed = {"refusal": False}
            return Completion(text="", parsed=parsed, usage={"in": 0, "out": 0})
        system = messages[0]["content"] if messages else ""
        with self.lock:
            self.calls.append({"messages": [dict(m) for m in messages], "model": model,
                               "schema": schema, "max_tokens": max_tokens, "effort": effort,
                               "cacheable": cacheable})
            item = None
            for i, entry in enumerate(self.replies):
                if isinstance(entry, tuple):
                    marker, candidate = entry
                    if marker in system:
                        item = candidate
                        self.replies.pop(i)
                        break
                else:
                    item = entry
                    self.replies.pop(i)
                    break
            if item is None:
                raise AssertionError(f"{self.name} out of replies: {len(self.calls)} calls")
        if callable(item):
            item = item()
        if isinstance(item, Exception):
            raise item
        if isinstance(item, Completion):   # a fully-scripted reply (empty/stop_reason cases)
            return item
        usage = {"in": 10, "out": 5}
        if isinstance(item, dict):
            return Completion(text=json.dumps(item), parsed=item if schema else None, usage=usage)
        return Completion(text=str(item), usage=usage)


class ScriptedRegistry(EndpointRegistry):
    def __init__(self, endpoint: ScriptedEndpoint):
        super().__init__(ServerConfig())
        self.endpoint = endpoint

    def get(self, name: str):
        # Wrap like the real registry so tests exercise the instrumentation seam. With the
        # default sink (None) the wrapper is a pure passthrough — existing tests are unaffected.
        from rsched.endpoints.instrument import InstrumentedEndpoint
        return InstrumentedEndpoint(self.endpoint)

    def resolve(self, name):
        # Every catalog name resolves to the one scripted endpoint. Carry the endpoint's
        # multimodal flag + context window onto the ModelRef the engine reads (supports_media /
        # compaction), bypassing the real catalog lookup (tests configure no catalog).
        return self.get(name), ModelRef(endpoint="scripted", model="test-model",
                                        multimodal=self.endpoint.multimodal,
                                        context_tokens=self.endpoint.context_tokens,
                                        name=name or "system")

    def for_model(self, kind, models, efforts):
        return self.resolve((models or {}).get(kind) or "system")

    def for_model_chain(self, kind, models, efforts):
        # the engine's failover seam walks the chain; scripted tests have a chain of one
        return [self.for_model(kind, models, efforts)]

    def for_uncensored(self, models, efforts):
        name = (models or {}).get("uncensored")
        return self.resolve(name) if name else None

    def for_system(self):
        return self.resolve("system")


def util(name, args=None, say="Running a util."):
    action = {"say": say, "kind": "util", "name": name}
    if args:
        action["args"] = args
    return action


def write_file(path, content="x", say="Writing a file."):
    return {"say": say, "kind": "write_file", "path": path, "content": content}


def spawn(prompt, label=None, workflow=None, say="Delegating."):
    action = {"say": say, "kind": "child", "prompt": prompt}
    if label:
        action["label"] = label
    if workflow:
        action["workflow"] = workflow
    return action


def subtask(prompt, label=None, workflow=None, turns=None, say="Running a subtask."):
    action = {"say": say, "kind": "child", "mode": "sequential", "prompt": prompt}
    if label:
        action["label"] = label
    if workflow:
        action["workflow"] = workflow
    if turns is not None:
        action["turns"] = turns
    return action


def wait_(n=None, all_=False, timeout_s=None, say="Waiting for children."):
    action = {"say": say, "kind": "wait"}
    if n is not None:
        action["n"] = n
    if all_:
        action["all"] = True
    if timeout_s is not None:
        action["timeout_s"] = timeout_s
    return action


#: What a scripted run writes as its verdict: an ANSWER that proposes nothing, so no card is
#: filed and no Decisions row appears for a test fixture.
NULL_VERDICT = f"{MARKER} none — scripted run, no recipe judged."


def with_verdict(action: dict) -> dict:
    """`action` with the verdict appended to a FINISH summary that lacks one.

    Every other kind passes through untouched, as does a finish whose summary already carries
    the marker — a test that writes its own verdict keeps it verbatim.
    """
    if action.get("kind") != "finish":
        return action
    summary = str(action.get("summary") or "")
    if MARKER in summary:
        return action
    return {**action, "summary": f"{summary}\n{NULL_VERDICT}" if summary else NULL_VERDICT}


def verdicted(reply):
    """One scripted reply, with any finish DICT in it carrying its verdict.

    Reaches the two shapes the endpoint reads as a dict: the bare action, and the
    `(system marker, action)` pair. A callable, an Exception or a `Completion` is the test
    scripting the raw wire and passes through.
    """
    if isinstance(reply, dict):
        return with_verdict(reply)
    if isinstance(reply, tuple) and len(reply) == 2 and isinstance(reply[1], dict):
        return (reply[0], with_verdict(reply[1]))
    return reply


def finish(status: str = "ok", summary: str = "done") -> dict:
    """A scripted finish action, carrying the verdict its run owes."""
    return with_verdict({"say": "Wrapping up.", "kind": "finish",
                         "status": status, "summary": summary})
