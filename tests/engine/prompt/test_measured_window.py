"""The token estimate is corrected by what the provider ACTUALLY counted: the measured ratio shrinks
the window this run works to, for its own compaction gate and for the model that would archive its
middle. Only a reading that can be a tokenizer's difference counts."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from loop_endpoints import FakeEndpoint
from prompt_loops import REF, loop_with_prompt
from rsched.config import ModelRef
from rsched.endpoints.base import Completion
from rsched.engine.context.compaction import estimate_input_tokens
from rsched.engine.models.completion import next_action
from rsched.engine.prompt import window
from rsched.engine.prompt.window import compact_if_needed, note_prompt_size


def test_estimate_alone_leaves_the_gate_shut(make_routine):
    """The control for the next test: the same prompt, unmeasured."""
    loop = loop_with_prompt(make_routine)
    loop._schema_off = True
    assert 100_000 < estimate_input_tokens(loop.messages) < 120_000
    compact_if_needed(loop, None, REF)
    assert loop._evict_warned is False


def test_reported_prompt_size_shrinks_the_run_local_window(make_routine):
    """The run is warned a turn before the middle goes, where a rejection would have come first."""
    loop = loop_with_prompt(make_routine)
    loop._schema_off = True
    note_prompt_size(loop, REF, {"in": 100_000, "cached_in": 50_000, "cache_write": 10_000})
    assert 1.3 < loop._token_ratio < 1.5
    compact_if_needed(loop, None, REF)
    assert loop._evict_warned is True


def test_a_short_prompt_never_writes_a_ratio(make_routine):
    """What a provider counts beside the messages is roughly fixed, so on a short prompt it is most of
    the reading."""
    loop = loop_with_prompt(make_routine, messages=1, body=2)
    note_prompt_size(loop, REF, {"in": 900})
    assert loop._token_ratio == 1.0


def test_a_heavy_estimate_and_a_wild_reading_are_both_clamped(make_routine):
    """An estimate that was too high needs no correction, and nine times is no tokenizer."""
    loop = loop_with_prompt(make_routine)
    loop._schema_off = True
    note_prompt_size(loop, REF, {"in": 60_000})
    assert loop._token_ratio == 1.0
    note_prompt_size(loop, REF, {"in": 900_000})
    assert loop._token_ratio == 2.0


def test_the_action_schema_is_subtracted_before_dividing(make_routine):
    """The provider counts it and the message list never carries it."""
    loop = loop_with_prompt(make_routine)
    loop._schema_off = True
    note_prompt_size(loop, REF, {"in": 160_000})
    without_schema = loop._token_ratio
    loop._schema_off = False
    note_prompt_size(loop, REF, {"in": 160_000})
    assert loop._token_ratio < without_schema


def test_the_ratio_is_measured_on_every_turn(make_routine):
    """One completion, one measurement."""
    ep = FakeEndpoint([Completion(text="", parsed={"kind": "finish", "status": "ok",
                                                    "summary": "s" * 200, "say": "done"},
                                   usage={"in": 160_000, "out": 10})])
    loop = loop_with_prompt(make_routine, ep)
    action, _usage = next_action(loop)
    assert action["kind"] == "finish"
    assert loop._token_ratio > 1.2


# --- the candidate that archives the middle ------------------------------------------------

#: The archival candidate and the run's own model alike, so that the measured ratio is the only
#: difference between them.
BIG = ModelRef(endpoint="ep", model="opus", name="opus", context_tokens=1_000_000, max_tokens=8_000)


@pytest.mark.parametrize(("ratio", "windows"), [(1.0, [1_000_000]), (1.6, [])],
                         ids=["nothing measured", "measured light"])
def test_an_archival_candidate_is_judged_on_the_measured_window(monkeypatch, ratio, windows):
    """The middle estimates 600,000 tokens: under 0.7 of the catalog's window, and over 0.7 of the
    one this run measured. Declined, the deterministic digest stands for those turns, and the
    record names the window it was judged on."""
    middle = [{"role": "user", "content": "x" * 105_000}] * 20
    edge = {"role": "user", "content": "x" * 1_000}
    events: list[dict] = []
    ctx = SimpleNamespace(
        server=SimpleNamespace(compaction_model=""), usage={}, phase="",
        routine=SimpleNamespace(models={}, efforts={}), tokens_remaining=lambda: None,
        stage_coverage=lambda: {"declared": [], "entered": [], "skipped": []},
        registry=SimpleNamespace(for_model=lambda *_a: ("tool-endpoint", BIG)),
        transcript=SimpleNamespace(event=lambda _kind, data: events.append(data)))
    loop = SimpleNamespace(ctx=ctx, messages=[edge] * 6 + middle + [edge] * 24, turn_records=[],
                           _last_compact_after=0, _stage_mark=None, _token_ratio=ratio)
    started: list[int] = []
    monkeypatch.setattr(window, "_warn_before_eviction", lambda *_a: False)
    monkeypatch.setattr(window, "maybe_compact",
                        lambda msgs, *_a: (msgs[:6] + msgs[-24:], {"mode": "digest"}))
    monkeypatch.setattr(window.archival, "start", lambda *a: started.append(a[3].context_tokens))
    compact_if_needed(loop, "main-endpoint", BIG)
    assert started == windows
    if windows:
        assert events[-1]["archival"] == "background"
    else:
        assert "no available model can archive it" in events[-1]["archival_skipped"]
        assert "1,000,000-token window" not in events[-1]["archival_skipped"]
