"""Every turn measures where its prompt went: one figure per composed section in prompt order, and the
growing part split into what the model said and what the engine handed back. It is a diagnosis for
the run view and changes nothing that is sent (D270)."""

from __future__ import annotations

import json
from types import SimpleNamespace

from prompt_loops import REF, loop_with_prompt
from rsched.core.paths import atomic_write_json, read_json
from rsched.engine.context.compaction import estimate_input_tokens
from rsched.engine.prompt import segments as prompt_segments
from rsched.engine.prompt.composer import join_sections
from rsched.engine.prompt.window import note_prompt_size
from run_builders import mk_run

#: A stand-in for `composer.system_sections`' return: (name, text) in PROMPT ORDER.
SECTIONS = [("harness", "h" * 7000), ("schema", "s" * 700), ("digest", "d" * 70)]


def _loop(messages: list[dict], segments: dict | None = None) -> SimpleNamespace:
    """The two things `note` touches: the message list, and the run context it records on."""
    return SimpleNamespace(messages=messages,
                           ctx=SimpleNamespace(prompt_segments=dict(segments or {})))


def test_every_always_on_section_is_measured_in_prompt_order() -> None:
    """The breakdown is the composer's own segmentation."""
    sizes = prompt_segments.of_sections(SECTIONS)
    assert list(sizes) == ["harness", "schema", "digest"]
    assert sizes["harness"] > sizes["schema"] > sizes["digest"] > 0


def test_the_growing_segments_are_split_by_who_said_it() -> None:
    """The system message is counted section by section, and not again."""
    loop = _loop([{"role": "system", "content": "S" * 9000},
                  {"role": "assistant", "content": "A" * 700},
                  {"role": "user", "content": "O" * 7000}],
                 prompt_segments.of_sections(SECTIONS))
    prompt_segments.note(loop)
    segs = loop.ctx.prompt_segments
    assert segs["history"] < segs["observations"]
    assert segs["observations"] == estimate_input_tokens([{"content": "O" * 7000}])
    assert segs["harness"] == prompt_segments.of_sections(SECTIONS)["harness"]


def test_a_turn_with_nothing_said_yet_measures_zero_not_the_system_prompt() -> None:
    """The first turn holds the system prompt alone."""
    loop = _loop([{"role": "system", "content": "S" * 9000}])
    prompt_segments.note(loop)
    assert loop.ctx.prompt_segments["history"] == estimate_input_tokens([])
    assert loop.ctx.prompt_segments["observations"] == estimate_input_tokens([])


def test_the_measurement_changes_not_one_byte_of_what_is_sent() -> None:
    """The list is measured in place, and the measurement did run."""
    sent_system = join_sections(SECTIONS)
    messages = [{"role": "system", "content": sent_system},
                {"role": "assistant", "content": '{"kind": "read_file"}'},
                {"role": "user", "content": "OBSERVATION",
                 "media": [{"path": "runs/20260101-000000/shot.png"}]}]
    sent_messages = json.dumps(messages, sort_keys=True)

    loop = _loop(messages, prompt_segments.of_sections(SECTIONS))
    prompt_segments.note(loop)

    assert join_sections(SECTIONS) == sent_system
    assert json.dumps(loop.messages, sort_keys=True) == sent_messages
    assert loop.messages is messages
    assert loop.ctx.prompt_segments["observations"] > 0


def test_the_turn_that_calibrates_the_window_records_the_breakdown(make_routine) -> None:
    """The one place that reads what the provider counted writes both."""
    loop = loop_with_prompt(make_routine)
    loop._schema_off = True
    assert not getattr(loop.ctx, "prompt_segments", None)
    note_prompt_size(loop, REF, {"in": 160_000})
    segs = loop.ctx.prompt_segments
    assert segs["observations"] > 0 and segs["history"] > 0
    assert segs["history"] + segs["observations"] <= estimate_input_tokens(loop.messages)


def test_the_run_detail_carries_the_breakdown_in_prompt_order(api_client, make_routine) -> None:
    """The run view draws it as the prompt, so the order is the composer's. A run that measured
    nothing has an empty one, and the console decides to draw no bar."""
    client, tmp = api_client
    make_routine(slug="segr")
    measured = mk_run(tmp / "routines" / "segr", "20260906-100000", "running")
    mk_run(tmp / "routines" / "segr", "20260906-110000", "finished")
    breakdown = {"harness": 2000, "schema": 700, "digest": 70, "history": 400,
                 "observations": 9000}
    atomic_write_json(measured / "status.json", {**read_json(measured / "status.json"),
                                                 "prompt_segments": breakdown})

    def served(ts: str) -> dict:
        return client.get(f"/api/runs/segr:{ts}").json()["prompt_segments"]

    assert list(served("20260906-100000").items()) == list(breakdown.items())
    assert served("20260906-110000") == {}
