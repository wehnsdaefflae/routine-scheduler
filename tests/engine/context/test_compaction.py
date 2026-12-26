"""The size gate and the pass it takes: the middle goes behind a digest of one line per turn while
the head and tail stay verbatim, at 60% of the window, or 80% once the provider serves from its
cache, or sooner where the token budget says so."""

from __future__ import annotations

import pytest

from gate_loops import gate_loop
from rsched.config import ModelRef
from rsched.engine.context.compaction import (
    KEEP_HEAD_MSGS,
    KEEP_TAIL_MSGS,
    estimate_input_tokens,
    maybe_compact,
    turn_record,
)
from rsched.engine.prompt.window import compact_if_needed

#: No output reservation, so the fraction of the window is the only gate.
REF = ModelRef("e", "m", context_tokens=100_000, max_tokens=0)


def _conversation(turns: int) -> tuple[list[dict], list[dict]]:
    messages = [{"role": "system", "content": "S" * 100}, {"role": "user", "content": "kickoff"}]
    records = []
    for turn in range(1, turns + 1):
        messages += [{"role": "assistant", "content": f"action {turn}"},
                     {"role": "user", "content": f"OBSERVATION {turn}: " + "o" * 400}]
        records.append(turn_record(turn, {"kind": "util", "name": f"cmd{turn}",
                                          "say": f"say {turn}."}))
    return messages, records


def test_the_middle_becomes_one_line_per_turn_between_an_intact_head_and_tail():
    """Every turn is either still there in full or named in the digest, never both and never
    neither; the pass is a pure function, so a repeat gives the same bytes."""
    messages, records = _conversation(40)
    before = [dict(m) for m in messages]
    cap = estimate_input_tokens(messages) * 0.6
    compacted, info = maybe_compact(messages, records, cap_tokens=cap)
    assert compacted[:KEEP_HEAD_MSGS] == messages[:KEEP_HEAD_MSGS]
    assert compacted[-KEEP_TAIL_MSGS:] == messages[-KEEP_TAIL_MSGS:]
    digest = compacted[KEEP_HEAD_MSGS]["content"]
    assert len(compacted) == KEEP_HEAD_MSGS + 1 + KEEP_TAIL_MSGS
    kept = {m["content"] for m in compacted}
    for turn in range(1, 41):
        assert (f'"say {turn}."' in digest) is not (f"action {turn}" in kept), turn
    assert info["elided_messages"] == len(messages) - KEEP_HEAD_MSGS - KEEP_TAIL_MSGS
    assert info["after_estimated_tokens"] < info["before_estimated_tokens"]
    assert messages == before
    assert maybe_compact(messages, records, cap_tokens=cap)[0] == compacted


def test_a_prompt_under_the_cap_is_returned_as_it_was():
    """The ordinary turn."""
    messages, records = _conversation(40)
    assert maybe_compact(messages, records, cap_tokens=10**9) == (messages, None)


@pytest.mark.parametrize(("usage", "compacts"), [({}, True), ({"cached_in": 5_000}, False)],
                         ids=["uncached, gate at 60%", "cached, gate at 80%"])
def test_a_provider_that_serves_from_cache_raises_the_gate(monkeypatch, usage, compacts):
    """A pass rewrites the prefix and loses the whole cache, so carried context is the cheaper
    choice for longer. The prompt is 70% of the window."""
    loop, calls = gate_loop(monkeypatch, usage=usage)
    compact_if_needed(loop, endpoint=None, ref=REF)
    assert bool(calls) is compacts


def test_the_budget_s_cap_is_the_one_the_pass_is_taken_under(monkeypatch):
    """The cap is the caller's: a second, stricter threshold inside the pass would make one the
    budget decided do nothing."""
    loop, calls = gate_loop(monkeypatch, usage={}, body=3_470, remaining=150_000,
                            real_compact=True)
    before = len(loop.messages)
    compact_if_needed(loop, endpoint=None, ref=REF)
    assert calls == ["llm"] and len(loop.messages) < before
    assert any("CONTEXT COMPACTED" in m["content"] for m in loop.messages)
