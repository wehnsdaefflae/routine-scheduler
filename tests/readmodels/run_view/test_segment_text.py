"""A segment of the prompt bar opens to its text: what grew during the run is replayed from the
transcript by the engine's own rendering, and a section nobody recorded says so and shows none."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rsched.core import memo
from rsched.engine.context.compaction import estimate_input_tokens
from rsched.engine.observations.render import format_observation
from rsched.engine.prompt.segments import GROWN_SEGMENTS
from rsched.readmodels.run_view import segment_text

TRANSCRIPT = [
    {"type": "header", "turn": 0, "payload": {"routine": "r"}},
    {"type": "assistant_action", "turn": 1,
     "payload": {"say": "looking", "kind": "read_file", "path": "a.txt"}},
    {"type": "observation", "turn": 1,
     "payload": {"kind": "read_file", "path": "a.txt", "content": "A" * 900,
                 "start_line": 1, "end_line": 1, "total_lines": 1}},
    {"type": "assistant_action", "turn": 2,
     "payload": {"say": "writing", "kind": "write_file", "path": "b.txt"}},
    {"type": "observation", "turn": 2,
     "payload": {"kind": "write_file", "path": "b.txt", "bytes": 12}},
]


@pytest.fixture
def run_dir(tmp_path) -> Path:
    run = tmp_path / "routine" / "runs" / "20261111-140003"
    run.mkdir(parents=True)
    return _write(run, TRANSCRIPT)


def _write(run: Path, events: list[dict]) -> Path:
    (run / "transcript.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events),
                                          encoding="utf-8")
    memo.reset()
    return run


def test_a_grown_segment_is_served_as_a_recording(run_dir):
    """What the model said, newest first, with the turn each was read from."""
    page = segment_text.page(run_dir, "history")
    assert page["recorded"] is True
    assert "what was sent" in page["note"] and "transcript" in page["note"]
    assert page["total"] == 2
    assert [r["turn"] for r in page["rows"]] == [2, 1]
    assert "write_file" in page["rows"][0]["preview"]


def test_an_observation_is_shown_as_the_model_read_it(run_dir):
    """By the same function as on the live path, so no second rendering can differ from it."""
    page = segment_text.page(run_dir, "observations")
    assert page["recorded"] is True and page["total"] == 2
    body = segment_text.body(run_dir, "observations", page["rows"][-1]["i"])
    assert body["text"] == format_observation(TRANSCRIPT[2]["payload"])
    assert "A" * 50 in body["text"]
    assert body["turn"] == 1


def test_an_always_on_section_says_its_text_is_not_recorded_and_shows_none(run_dir):
    """A text labelled as the prompt that is not the prompt is worse than none."""
    for name in ("harness", "schema", "instruction", "capabilities", "digest", "reports"):
        page = segment_text.page(run_dir, name)
        assert page["recorded"] is False, name
        assert page["rows"] == [] and page["total"] == 0, name
        assert "never stored" in page["note"], name
        body = segment_text.body(run_dir, name, 0)
        assert body["text"] == "" and body["recorded"] is False


def test_the_rows_tokens_add_up_to_the_segments(run_dir):
    """The number the bar draws can be checked against them."""
    page = segment_text.page(run_dir, "observations")
    assert sum(int(r["tokens"]) for r in page["rows"]) == page["tokens"]
    whole = [{"content": segment_text.body(run_dir, "observations", r["i"])["text"]}
             for r in page["rows"]]
    assert page["tokens"] == sum(estimate_input_tokens([m]) for m in whole)


def test_a_body_is_a_second_call_so_the_rows_stay_small(run_dir):
    """A segment runs to hundreds of thousands of tokens, so a row carries a preview and its text is
    fetched alone."""
    row = next(r for r in segment_text.page(run_dir, "observations")["rows"]
               if r["chars"] > segment_text.PREVIEW_CHARS)
    assert len(row["preview"]) == segment_text.PREVIEW_CHARS and row["truncated"] is True
    assert len(segment_text.body(run_dir, "observations", row["i"])["text"]) == row["chars"]


def test_every_segment_measured_as_growing_can_be_opened(run_dir):
    """One list of them, or the page would offer what the server refuses."""
    for name in set(GROWN_SEGMENTS.values()):
        assert segment_text.page(run_dir, name)["recorded"] is True


def test_a_row_that_is_no_longer_there_is_said_and_not_raised(run_dir):
    """The run grew while the reader kept the page open."""
    out = segment_text.body(run_dir, "history", 999)
    assert out["missing"] is True and out["text"] == ""


def test_a_run_with_no_transcript_reads_as_empty(tmp_path):
    """The page may be read before the first event."""
    empty = tmp_path / "runs" / "x"
    empty.mkdir(parents=True)
    memo.reset()
    page = segment_text.page(empty, "history")
    assert page["recorded"] is True and page["rows"] == [] and page["total"] == 0


def test_a_row_keeps_its_turn_past_events_that_make_no_message(run_dir):
    """A collected child run, a command and a note the boot writes are recorded without one: paired
    by count, every later row would move onto an earlier turn."""
    wrote = {"kind": "write_file", "path": "late.txt", "bytes": 1}
    events = [
        {"type": "user_injection", "payload": {"text": "resumed", "source": "engine",
                                               "replay": False}},
        {"type": "assistant_action", "turn": 1, "payload": {"kind": "wait", "say": "waiting"}},
        {"type": "child_end", "payload": {"n": 1, "status": "ok", "summary": "done"}},
        {"type": "observation", "turn": 1,
         "payload": {"kind": "wait", "finished": [{"n": 1, "label": "c", "status": "ok",
                                                   "turns": 1, "summary": "done"}],
                     "running": []}},
        {"type": "user_injection", "payload": {"text": "/status", "command": True}},
        {"type": "observation", "payload": {**wrote, "path": "cmd.txt", "user_command": True}},
        {"type": "assistant_action", "turn": 2, "payload": {"kind": "write_file", "say": "x"}},
        {"type": "observation", "turn": 2, "payload": wrote},
    ]
    _write(run_dir, events)
    rows = segment_text.page(run_dir, "observations")["rows"]
    assert "late.txt" in rows[0]["preview"]
    assert [r["turn"] for r in rows] == [2, 1, 1]
    assert segment_text.body(run_dir, "observations", rows[0]["i"])["turn"] == 2
