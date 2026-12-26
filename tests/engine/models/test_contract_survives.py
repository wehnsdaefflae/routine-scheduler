"""A run served without a grammar can read its action contract on EVERY turn, however small the
window: a note the archive pass elided or the clamp cut is not one the run was told."""

from __future__ import annotations

import json

import pytest

from loop_endpoints import FakeEndpoint, FakeRegistry, fake_loop
from rsched.config import ModelRef
from rsched.engine.actions.kindsurface import schema_for_kinds
from rsched.engine.context.compaction import estimate_input_tokens
from rsched.engine.loop import enginenote, history
from rsched.engine.models import serving
from rsched.engine.prompt import schemaindex
from rsched.runs.transcript import read_events


class _Plain(FakeRegistry):
    """One endpoint that enforces no schema, behind a window of `window` tokens."""

    def __init__(self, window: int):
        endpoint = FakeEndpoint([])
        endpoint.schema_mode = "none"
        super().__init__(endpoint, main_name=f"plain-{window}")
        self.window = window

    def for_model_chain(self, kind, models, efforts):
        return [(self.main_ep, ModelRef(self.main_name, "m", context_tokens=self.window,
                                        max_tokens=1_000))]


def _loop(make_routine, window: int, slug: str = "ref"):
    loop = fake_loop(make_routine, _Plain(window), slug=slug)
    loop.action_schema = schema_for_kinds(None, reminders=False)
    loop._schema_is_index = True
    loop.messages = [{"role": "system", "content": "the composed prompt"}]
    return loop


def _readable(loop) -> int:
    """How many whole copies of the contract the prompt holds."""
    contract = json.dumps(loop.action_schema, indent=1, ensure_ascii=False)
    return sum(contract in m["content"] for m in loop.messages)


def _turn(loop, body: str) -> None:
    loop.ctx.turn += 1
    loop.turn_records.append({"turn": loop.ctx.turn, "kind": "util", "brief": "x", "say": "x"})
    loop.messages += [{"role": "assistant", "content": "{}"}, {"role": "user", "content": body}]


@pytest.fixture
def cost(make_routine) -> int:
    """What the contract takes, in estimated tokens."""
    loop = _loop(make_routine, 1_000_000, slug="cost")
    serving.serve_turn_head(loop)
    return estimate_input_tokens(loop.messages)


def test_a_small_window_cuts_observations_before_the_contract(make_routine, cost):
    """The contract is the largest body in the prompt, which is what the clamp cuts first."""
    window = 2 * cost + 12_000      # the schema is reserved apart, beside the message list
    loop = _loop(make_routine, window)
    for _ in range(6):
        serving.serve_turn_head(loop)
        assert _readable(loop) == 1
        _turn(loop, "o" * 12_000)
    serving.serve_turn_head(loop)
    assert _readable(loop) == 1
    assert any("elided by window clamp" in m["content"] for m in loop.messages)


def test_a_contract_archived_with_the_middle_is_stated_again(make_routine, cost):
    loop = _loop(make_routine, 4 * cost + 60_000)
    for _ in range(3):
        _turn(loop, "early")
    serving.serve_turn_head(loop)
    for _ in range(40):
        _turn(loop, "o" * 14_000)
        serving.serve_turn_head(loop)
        assert _readable(loop) == 1
    assert any(m["content"].startswith("CONTEXT COMPACTED") for m in loop.messages)


def test_a_resumed_leg_reads_the_replayed_contract_and_is_not_told_twice(make_routine):
    loop = _loop(make_routine, 1_000_000)
    serving.serve_turn_head(loop)
    replayed = [m["content"] for m in loop.messages]
    resumed = fake_loop(make_routine, _Plain(1_000_000), slug="resumed")
    resumed.action_schema, resumed._schema_is_index = loop.action_schema, True
    resumed.messages = [{"role": "user", "content": body} for body in replayed]
    serving.serve_turn_head(resumed)
    assert _readable(resumed) == 1


def test_a_resume_replays_only_the_last_of_several_statements(make_routine):
    """The live prompt never held two, and the clamp would cut observations to keep them all."""
    loop = _loop(make_routine, 1_000_000)
    serving.serve_turn_head(loop)
    note = loop.messages[-1]["content"].removeprefix(enginenote.message(""))
    said = {"type": "user_injection", "payload": {"text": note, "source": "engine"}}
    other = {"type": "user_injection", "payload": {"text": "carry on", "source": "engine"}}
    messages, _last, _records = history.replay_messages([said, other, said])
    assert [m["content"] for m in messages] == [
        enginenote.message("carry on"), enginenote.message(note)]


def _statements(loop) -> int:
    """How many times the transcript says the contract was stated."""
    events, _ = read_events(loop.ctx.run_dir / "transcript.jsonl")
    return sum(str(e["payload"].get("text", "")).startswith("this turn is served without")
               for e in events if e["type"] == "user_injection")


def test_a_window_too_small_for_the_contract_keeps_one_cut_copy(make_routine, cost):
    """It goes last, and the cut copy stays as it is: stated again it would be cut again, with a
    transcript record and a rewritten prompt every turn. A larger window gets it whole."""
    loop = _loop(make_routine, cost + cost // 2 + 1_100)
    opening = enginenote.message("this turn is served without")
    for _ in range(4):
        serving.serve_turn_head(loop)
        schemaindex.request_contract(loop, loop.ctx.registry.main_ep, None,
                                     window=loop.ctx.registry.window)
        _turn(loop, "short")
        assert sum(m["content"].startswith(opening) for m in loop.messages) == 1
        assert _readable(loop) == 0
        assert _statements(loop) == 1
    loop.ctx.registry.window = 1_000_000
    serving.serve_turn_head(loop)
    assert _readable(loop) == 1 and _statements(loop) == 2


def test_a_contract_cut_for_a_small_window_is_stated_again_in_the_large_one(make_routine, cost):
    """A fallback with a small window serves one turn between two of a model that can hold it."""
    small, large = cost + cost // 2 + 1_100, 1_000_000
    loop = _loop(make_routine, large)
    for window, whole in ((large, 1), (small, 0), (large, 1)):
        loop.ctx.registry.window = window
        serving.serve_turn_head(loop)
        assert _readable(loop) == whole
        _turn(loop, "short")
