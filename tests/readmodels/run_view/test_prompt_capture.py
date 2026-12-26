"""The text of the always-on prompt's sections, kept once per leg in the run dir, so the whole prompt
can be read afterwards: exactly what was composed, and never a reason for a run to fail."""

from __future__ import annotations

import json
from types import SimpleNamespace

from rsched.core import memo
from rsched.engine.prompt import capture, segments
from rsched.readmodels.run_view import segment_text

SECTIONS = [("harness", "H" * 2000), ("schema", "S" * 500),
            ("instruction", "do the thing"), ("digest", "state: fresh")]


def test_the_capture_lands_in_the_run_dir_with_every_section(tmp_path):
    """In prompt order, with each one's size."""
    capture.write(tmp_path, SECTIONS)
    assert capture.path(tmp_path).name == capture.FILE
    raw = json.loads(capture.path(tmp_path).read_text(encoding="utf-8"))
    assert [r["name"] for r in raw["sections"]] == [n for n, _ in SECTIONS]
    assert raw["sections"][0]["chars"] == 2000
    back = capture.read(tmp_path)
    assert back["instruction"]["text"] == "do the thing"
    assert back["harness"]["truncated"] is False


def test_a_resumed_legs_prompt_replaces_the_one_before(tmp_path):
    """It composes its sections anew, so the file describes the leg that runs."""
    capture.write(tmp_path, SECTIONS)
    capture.write(tmp_path, [("instruction", "a different task")])
    back = capture.read(tmp_path)
    assert set(back) == {"instruction"} and back["instruction"]["text"] == "a different task"


def test_a_run_dir_that_cannot_be_written_costs_the_capture_alone(tmp_path):
    """A diagnostic is no reason for a run not to start."""
    capture.write(tmp_path / "does" / "not" / "exist", SECTIONS)
    assert capture.read(tmp_path / "does" / "not" / "exist") == {}


def test_a_run_with_no_capture_reads_as_nothing_recorded(tmp_path):
    """And the page says so."""
    assert capture.read(tmp_path) == {}
    page = segment_text.page(tmp_path, "harness")
    assert page["recorded"] is False and "never stored" in page["note"]


def test_a_captured_section_is_served_and_labelled_as_this_legs_composed_text(tmp_path):
    """It is sent again word for word every turn, and the page says that this is what it shows."""
    run_dir = tmp_path / "runs" / "20261111-140003"
    run_dir.mkdir(parents=True)
    capture.write(run_dir, SECTIONS)
    memo.reset()
    page = segment_text.page(run_dir, "harness")
    assert page["recorded"] is True
    assert "composed section" in page["note"] and "every turn of this leg" in page["note"]
    assert page["total"] == 1 and page["rows"][0]["chars"] == 2000
    body = segment_text.body(run_dir, "harness", 0)
    assert body["text"] == "H" * 2000 and body["recorded"] is True


def test_an_oversized_section_is_cut_and_says_so(tmp_path):
    """With its true size beside the part that was kept."""
    capture.write(tmp_path, [("digest", "D" * (capture.SECTION_MAX + 10))])
    row = capture.read(tmp_path)["digest"]
    assert row["truncated"] is True
    assert len(row["text"]) == capture.SECTION_MAX
    assert row["chars"] == capture.SECTION_MAX + 10


def test_the_text_and_its_measured_size_come_from_one_call(tmp_path):
    """So they never describe two prompts."""
    ctx = SimpleNamespace(run_dir=tmp_path)
    chars, tokens = segments.note_sections(ctx, SECTIONS)
    assert chars == {n: len(t) for n, t in SECTIONS}
    assert set(tokens) == {n for n, _ in SECTIONS}
    assert capture.read(tmp_path)["harness"]["chars"] == chars["harness"]


def test_the_captured_text_is_the_composed_one_byte_for_byte(tmp_path):
    """One stripped blank would make it a paraphrase."""
    odd = [("instruction", " leading and trailing \n\n ragged\ttabs \u2028and a line sep ")]
    capture.write(tmp_path, odd)
    assert capture.read(tmp_path)["instruction"]["text"] == odd[0][1]
