"""F278: the window guard. A provider 400 stating a SMALLER context window than the
catalog claims means the model config lies — the guard parses the stated maximum,
shrinks the run-local window, re-clamps and retries the same model exactly once.
Drives completion.next_action directly with fake endpoints (no network)."""

from __future__ import annotations

import pytest

from loop_endpoints import _FakeEndpoint, _loop
from rsched.config import ModelRef
from rsched.endpoints.base import Completion, EndpointError
from rsched.engine.context.compaction import estimate_input_tokens
from rsched.engine.models.completion import next_action
from rsched.engine.models.overflow import parse_overflow_limit

VALID = Completion(text="", parsed={"kind": "read_file", "path": "state/probe.txt",
                                    "say": "reading"}, usage={"in": 1, "out": 1})
# The provider vocabulary observed live on 2026-08-05 (nano-gpt, openai-compatible).
OVERFLOW = ("This model's maximum context length is 65536 tokens. However, you requested "
            "81746 tokens (65362 in the messages, 16384 in the completion). Please reduce "
            "the length of the messages or completion. (context_length_exceeded)")


class _Registry:
    """A chain of one model whose CATALOG window (250k tokens) exceeds the
    provider's real 65,536 — the exact F278 configuration."""

    def __init__(self, ep):
        self.ep = ep

    def for_model(self, kind, models, efforts):
        return self.ep, ModelRef("main-ep", "main-model",
                                 context_tokens=250_000, max_tokens=16_384)

    def for_model_chain(self, kind, models, efforts):
        return [self.for_model(kind, models, efforts)]

    def for_uncensored(self, models, efforts):
        return None


def test_parse_overflow_limit_variants():
    # R3108 replaced the phrase lists with what the failure DECLARED, so a specimen has to be a
    # shape the wire produces: `raise_for_status` renders `<name>: HTTP <nnn>: <body>` and
    # attaches the decoded error object. OVERFLOW still reads, because the provider's own enum
    # token `context_length_exceeded` is in it. The second line below used to be bare prose
    # ("request exceeds the context window of 32768 tokens") with no status and no error object
    # — nothing declared, so nothing structural to decide on. It now carries the 400 and the
    # code a provider actually sends, which is the whole point of the change: a sentence no
    # longer moves the run's window.
    assert parse_overflow_limit(OVERFLOW) == 65536
    assert parse_overflow_limit(
        'prov: HTTP 400: {"error":{"code":"context_length_exceeded","message":"request '
        'exceeds the context window of 32768 tokens"}}') == 32768
    assert parse_overflow_limit("boom 401 unauthorized") is None          # not an overflow
    assert parse_overflow_limit("context_length_exceeded") is None        # no stated figure


def test_overflow_shrinks_window_and_retries_same_model(make_routine):
    ep = _FakeEndpoint([EndpointError(OVERFLOW), VALID])
    loop = _loop(make_routine, _Registry(ep))
    loop.messages.append({"role": "user", "content": "x" * 400_000})
    action, _usage = next_action(loop)
    assert action["kind"] == "read_file"      # the corrected retry produced the turn
    assert ep.calls == 2                      # one overflow + one clean retry, same model
    # run-local correction: 65,536 tokens — re-applied on every later pick
    assert loop._window_overrides[("main-ep", "main-model")] == 65_536
    # the prompt was re-clamped under the corrected hard ceiling (49,152 input tokens)
    assert estimate_input_tokens(loop.messages) <= 49_152
    # audit trail: transcript compaction event + the health event naming the bad entry
    assert "window_guard" in (loop.ctx.run_dir / "transcript.jsonl").read_text()
    health = (loop.ctx.server.routines_home / ".control" / "health-events.jsonl")
    assert "model_window_corrected" in health.read_text()


def test_second_overflow_never_loops(make_routine):
    ep = _FakeEndpoint([EndpointError(OVERFLOW)])   # keeps overflowing after correction
    loop = _loop(make_routine, _Registry(ep))
    with pytest.raises(EndpointError):
        next_action(loop)
    assert ep.calls == 2   # original + the one corrected retry; then honest failure


def test_stated_max_at_or_above_config_declines(make_routine):
    # 250,000 stated tokens = the configured window, so THIS guard declines: the catalog
    # entry is truthful and there is nothing to correct. The prompt is still over the wall,
    # though, and since 2026-09-21 the oversize net (_recover_oversize_prompt) owns that
    # case — it re-runs the shrink path under the provider's own figure. Here the prompt is
    # a single short message with no middle to elide and no body over the clamp minimum, so
    # shrinking is impossible and the turn dies LOUDLY naming its size, which is the point:
    # it never advances the fallback chain, because every other model gets the same prompt.
    # R3108: the wire shape, not bare prose — a declared code plus the stated figure.
    ep = _FakeEndpoint([EndpointError(
        'prov: HTTP 400: {"error":{"code":"context_length_exceeded","message":"maximum '
        'context length is 250000 tokens"}}')])
    loop = _loop(make_routine, _Registry(ep))
    with pytest.raises(EndpointError) as exc:
        next_action(loop)
    assert "too long" in str(exc.value).lower()
    assert ep.calls == 1                      # never re-sent, never failed over
    # and it leaves NO window correction behind: a figure derived from a failure would be
    # re-applied to every later pick of this model by _override_window
    assert getattr(loop, "_window_overrides", {}) == {}


def test_non_overflow_error_is_untouched(make_routine):
    ep = _FakeEndpoint([EndpointError("boom 500 internal")])
    loop = _loop(make_routine, _Registry(ep))
    with pytest.raises(EndpointError):
        next_action(loop)
    assert ep.calls == 1
    assert getattr(loop, "_window_overrides", {}) == {}
