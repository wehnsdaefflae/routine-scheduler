"""The scripted engine harness: `ScriptedEndpoint`, a fake MODEL that answers from a reply script,
`ScriptedRegistry`, which resolves every model name to it, the one-phase workflow a scripted
routine runs, and the action builders the scripts are written in. The `scripted` fixture of the
root conftest wires the first two into `run_routine`.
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
    """A model endpoint that answers `complete()` from a script, `replies`, oldest entry first.

    An entry is one of:

    - a dict: an action, sent as its JSON text (and as `parsed` when the call carried a schema);
    - a str: raw text the model said;
    - a `Completion`: returned verbatim, for a stop reason, a usage or an empty reply;
    - an Exception: raised, as a transport failure is;
    - a callable: called, for its side effect, and what it returns is any of the above;
    - a `(marker, entry)` tuple: `entry`, held for a call whose SYSTEM prompt contains `marker`.
      Calls that do not match pass over it, which is how one script answers a parent and its
      children (`scripted_run.PARENT` marks the parent).

    A call takes the first entry it may take, under a lock, so concurrent children never share
    one. When none is left the call raises `AssertionError("<name> out of replies: N calls")`.
    What is left over at the end is NOT asserted: a test that needs its whole script consumed
    checks `replies == []`.

    `calls` records every answered call: `messages`, `model`, `schema`, `max_tokens`, `effort`,
    `cacheable`. The usage is 10 tokens in and 5 out per reply. Two things happen on their own,
    because every run asks for them: the refusal classifier is told "not a refusal", unrecorded
    and unbilled, and a finish DICT without a recipe verdict gets one (`with_verdict`) — a test
    about a finish that owes a verdict scripts it as a `Completion`.
    """

    def __init__(self, replies: list, multimodal: bool = False):
        self.replies = [verdicted(r) for r in replies]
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
            # The classifier rides this endpoint on EVERY free-text reply and finish summary;
            # answered out of band, a script and its usage stay exactly as written.
            return Completion(text="", parsed={"refusal": False}, usage={"in": 0, "out": 0})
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
    """Every model name, role and failover chain resolves to the one scripted endpoint; only
    `for_uncensored` answers None, unless the routine names an uncensored model."""

    def __init__(self, endpoint: ScriptedEndpoint):
        super().__init__(ServerConfig())
        self.endpoint = endpoint

    def get(self, name: str):
        # Wrapped like the real registry, so a test exercises the instrumentation seam.
        from rsched.endpoints.instrument import InstrumentedEndpoint
        return InstrumentedEndpoint(self.endpoint)

    def resolve(self, name):
        # The multimodal flag and the window ride the ModelRef, where the engine reads them.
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
