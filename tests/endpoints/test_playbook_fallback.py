"""Saving a conversation as a playbook tries the configured fallback chain: a transport failure advances it,
an auth failure or a bad answer does not, and an exhausted one surfaces and writes nothing (F907)."""

from __future__ import annotations

import functools
import json

import pytest

from rsched.authoring import playbook_distill
from rsched.endpoints.base import Completion, EndpointError

#: A reply in the shape `_normalize` consumes — the body key is `main`, not `main_body`,
#: which is what `_normalize` RETURNS and its guard would reject here as an empty body.
GOOD = {"slug": "a-playbook", "title": "A playbook", "when": "when asked",
        "axis": "the axis", "tags": ["one"], "main": "## Instructions\n1. Do the thing.",
        "details": []}


class _Ref:
    """A chain member's attributes, as `resolve_chain` resolves them — each rung its own."""

    def __init__(self, name, effort="high", temperature=0.2, max_tokens=4096):
        self.name, self.model = name, f"provider/{name}"
        self.effort, self.temperature, self.max_tokens = effort, temperature, max_tokens
        self.endpoint = "stub"


#: A rung's reply is the REAL dataclass: a hand-rolled stand-in lacks whatever production reads
#: next, and here that is `is_empty()` — `endpoints/subcall` consults it on every engine subcall,
#: so silence is named rather than parsed as JSON. `text` is defaulted because
#: these rungs answer with a parsed object; a rung that answers TEXT passes its own.
_Comp = functools.partial(Completion, text="")


class _Endpoint:
    """One rung. `outcome` is what its `complete` does: an exception to raise, or a reply."""

    def __init__(self, ref, outcome):
        self.ref, self.outcome = ref, outcome
        self.calls: list[dict] = []

    def complete(self, messages, **kw):
        self.calls.append(kw)
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


class _Server:
    system_model = "Primary"
    system_effort = "high"


def _wire(monkeypatch, rungs):
    """Install a chain of `(name, outcome)` rungs and return the endpoint stubs, in order."""
    chain = []
    for name, outcome in rungs:
        ref = _Ref(name)
        chain.append((_Endpoint(ref, outcome), ref))

    class _Registry:
        def __init__(self, server):
            self.server = server

        def for_system(self):
            return chain[0]

        def resolve_chain(self, name, effort=None):
            return list(chain)

    import rsched.endpoints as endpoints_pkg
    monkeypatch.setattr(endpoints_pkg, "EndpointRegistry", _Registry)

    def _next_after(ch, failed, **kw):
        idx = next((i for i, (_ep, ref) in enumerate(ch) if ref.name == failed.name), None)
        if idx is None or idx + 1 >= len(ch):
            return None
        return ch[idx + 1]

    from rsched.endpoints import failover
    monkeypatch.setattr(failover, "next_after", _next_after)
    return [ep for ep, _ref in chain]


def test_a_retryable_failure_advances_to_the_configured_backup(monkeypatch):
    """The operator's own case: a 429 on the head must reach the backup, not an HTTP 502."""
    rungs = _wire(monkeypatch, [
        ("Primary", EndpointError("429 from the credential pool", retryable=True)),
        ("Backup", _Comp(parsed=GOOD)),
    ])

    out = playbook_distill._infer(_Server(), "prompt", purpose="p", kind="save-playbook")

    assert out["slug"] == "a-playbook"
    assert len(rungs[0].calls) == 1, "the head was not even tried"
    assert len(rungs[1].calls) == 1, "the configured backup was never tried"
    # each rung keeps its own parameters, and the schema and timeout are untouched
    assert rungs[1].calls[0]["effort"] == "high"
    assert rungs[1].calls[0]["timeout"] == 180
    assert rungs[1].calls[0]["schema"] is playbook_distill.PLAYBOOK_SCHEMA
    assert rungs[1].calls[0]["max_tokens"] == 4096


def test_an_auth_failure_does_not_walk_the_chain(monkeypatch):
    """The same credential fails on every rung, so a fallback would multiply one real error."""
    rungs = _wire(monkeypatch, [
        ("Primary", EndpointError("401 bad key", auth=True)),
        ("Backup", _Comp(parsed=GOOD)),
    ])

    with pytest.raises(EndpointError):
        playbook_distill._infer(_Server(), "prompt", purpose="p", kind="save-playbook")

    assert rungs[1].calls == [], "an auth failure was failed over — the key is the same there"


def test_a_malformed_reply_is_not_a_transport_failure(monkeypatch):
    """A model that answered badly must not be retried as though it had not answered."""
    rungs = _wire(monkeypatch, [
        ("Primary", _Comp(parsed=None, text="not json at all")),
        ("Backup", _Comp(parsed=GOOD)),
    ])

    with pytest.raises((json.JSONDecodeError, ValueError)):
        playbook_distill._infer(_Server(), "prompt", purpose="p", kind="save-playbook")

    assert rungs[1].calls == [], "a malformed reply walked the chain"


def test_an_exhausted_chain_propagates_and_names_what_it_tried(monkeypatch):
    """Nothing is written on failure — the route surfaces the error, as it always did."""
    _wire(monkeypatch, [
        ("Primary", EndpointError("429 again", retryable=True)),
        ("Backup", EndpointError("503 too", retryable=True)),
    ])

    with pytest.raises(EndpointError) as caught:
        playbook_distill._infer(_Server(), "prompt", purpose="p", kind="save-playbook")

    message = str(caught.value)
    assert "exhausted" in message
    assert "Primary" in message and "Backup" in message, message

def test_a_registry_without_a_chain_propagates_the_original_failure(monkeypatch):
    """The chain is resolved lazily, so a registry that cannot produce one (a test double, a
    server with no catalog) must surface the transport error itself — never a second error
    raised while looking for a fallback."""
    class _Registry:
        def __init__(self, server):
            pass

        def for_system(self):
            ref = _Ref("Only")
            return _Endpoint(ref, EndpointError("429 and nothing else", retryable=True)), ref

        def resolve_chain(self, name, effort=None):
            raise TypeError("resolve() takes 2 positional arguments but 3 were given")

    import rsched.endpoints as endpoints_pkg
    monkeypatch.setattr(endpoints_pkg, "EndpointRegistry", _Registry)

    with pytest.raises(EndpointError) as caught:
        playbook_distill._infer(_Server(), "prompt", purpose="p", kind="save-playbook")

    assert "429 and nothing else" in str(caught.value)
    assert "exhausted" not in str(caught.value)
