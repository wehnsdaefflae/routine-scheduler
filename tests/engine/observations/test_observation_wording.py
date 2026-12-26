"""What the run reads for a result: the fact that decides its next step, in the kind's own words —
including the kinds that are retired, whose recorded results a resumed leg renders again."""

from __future__ import annotations

import pytest

from rsched.core.actionkinds import KINDS
from rsched.engine.observations import retired
from rsched.engine.observations.render import format_observation
from rsched.engine.observations.truncation import OBS_CAP_CHARS, truncate

CHILD = {"kind": "child", "n": 1, "label": "l", "workflow": "general-task", "running": 1}


@pytest.mark.parametrize(("obs", "parts"), [
    ({"kind": "util", "name": "websearch", "exit": 0, "stdout": "out", "stderr": ""},
     ["exit 0", "out"]),
    ({"kind": "util", "name": "nope", "missing": True, "available": []}, ["does not exist"]),
    ({"kind": "util", "name": "list", "listing": "- websearch — search"},
     ["available global utils", "- websearch — search"]),
    ({"kind": "write_util", "name": "u", "selftest_ok": True, "created": True},
     ["selftest passed"]),
    ({"kind": "write_util", "name": "u", "selftest_ok": False, "output": "boom"},
     ["selftest FAILED", "boom"]),
    ({"kind": "write_util", "name": "u", "pending_approval": True, "qid": "q1"},
     ["approval requested"]),
    ({"kind": "read_file", "path": "f", "start_line": 1, "end_line": 2, "total_lines": 9,
      "content": "c"}, ["lines 1-2 of 9"]),
    ({"kind": "read_file", "files": [
        {"path": "a.md", "start_line": 1, "end_line": 2, "total_lines": 2, "content": "A"},
        {"path": "b.md", "error": "no such file"}]},
     ["2 files", "--- a.md (lines 1-2 of 2) ---\nA", "--- b.md FAILED: no such file"]),
    ({"kind": "write_file", "path": "f", "bytes": 5}, ["wrote 5 bytes"]),
    ({"kind": "edit_file", "path": "f.md", "replacements": 1, "bytes": 9},
     ["replaced 1 occurrence"]),
    ({"kind": "edit_file", "path": "f.md", "error": "anchor not found"},
     ["FAILED", "anchor not found"]),
    ({"kind": "ask_user", "qid": "q", "mode": "deferred"}, ["filed as deferred"]),
    ({"kind": "ask_user", "answered": True, "answer": "A"}, ["user answered", "A"]),
    (CHILD, ["parallel"]),
    ({"kind": "child", "rejected": True, "reason": "cap"}, ["REJECTED", "cap"]),
    ({"kind": "children", "rows": [
        {"n": 2, "label": "x", "workflow": "w", "state": "running", "turns": 1,
         "elapsed_s": 2.0, "summary_head": ""}]}, ["#2"]),
    ({"kind": "kill", "n": 2, "killed": True, "status": "aborted"}, ["terminated"]),
    ({"kind": "wait", "timed_out": False, "finished": [
        {"n": 1, "label": "x", "status": "ok", "turns": 2, "summary": "s"}]}, ["FINISHED"]),
    ({"kind": "llm", "reply": "r"}, ["OBSERVATION (llm reply):\nr"]),
    ({"kind": "llm", "error": "no key"}, ["OBSERVATION (llm subcall FAILED): no key"]),
    ({"kind": "decide", "error": "no key"}, ["OBSERVATION (decide FAILED): no key"]),
], ids=lambda value: value["kind"] if isinstance(value, dict) else "")
def test_a_result_says_what_happened(obs, parts):
    """One row per shape a handler returns."""
    text = format_observation(obs)
    assert text.startswith("OBSERVATION (")
    for part in parts:
        assert part in text


@pytest.mark.parametrize(("output", "said", "unsaid"), [
    (('exit 1\nstderr:\nTraceback (most recent call last):\n'
     '  File "/lib/utils/doc/main.py", line 1751, in <module>\n'
     "    sys.exit(main())\nNameError: name 'to_main' is not defined"),
     ["failed AT IMPORT", "no selftest check ran", "Fix the load, not the test logic"], ["INSIDE a check"]),
    (('exit 1\nstderr:\nTraceback (most recent call last):\n'
     '  File "/lib/utils/doc/main.py", line 1751, in <module>\n'
     "    sys.exit(main())\n"
     '  File "/lib/utils/doc/main.py", line 900, in selftest\n'
     "    assert pages == 2\nAssertionError"), ["failed INSIDE a check"], ["AT IMPORT"]),
    ("exit 2\nstderr:\nusage: gu u [--selftest]", [], ["AT IMPORT", "INSIDE a check"]),
], ids=["at import", "in a check", "no traceback"])
def test_a_failed_selftest_names_the_phase_it_failed_in(output, said, unsaid):
    """A util that never loaded and one whose check failed need opposite fixes; an output that
    shows neither gets no guess."""
    text = format_observation({"kind": "write_util", "name": "doc", "selftest_ok": False,
                               "output": output})
    assert "selftest FAILED" in text
    assert all(part in text for part in said) and not any(part in text for part in unsaid)


def test_ordered_output_keeps_its_head_and_says_where_to_read_on():
    """The rest is spilled, so the run goes on IN SEQUENCE from the file, by the arguments it is
    given."""
    text = "A" * OBS_CAP_CHARS + "TAIL-MARKER"
    out, cut = truncate(text, keep="head")
    assert cut and out.split("\n[... output truncated")[0] == text[:OBS_CAP_CHARS]
    assert "TAIL-MARKER" not in out and "head+tail" not in out
    assert f"read_file it with start_line=1 start_char={OBS_CAP_CHARS}" in out


def test_a_long_text_keeps_its_head_and_its_tail_and_says_it_was_cut():
    """A traceback's end is the repair material. Text at the cap is untouched."""
    assert truncate("x" * 100, cap=100) == ("x" * 100, False)
    text, cut = truncate("H" * 900 + "T" * 900, cap=100)
    assert cut and text.startswith("H") and text.endswith("T")
    assert "output truncated: showing 100 of 1800 chars (head+tail)" in text


def test_a_recorded_decide_result_reads_as_it_did_live():
    """Byte for byte: a transcript that renders differently after an upgrade reads as another
    run, and its replay no longer matches the prompt the provider cached (D288)."""
    text = format_observation({"kind": "decide", "model": "vl8b",
                               "files": [{"path": "a.png", "as": "image"}], "answers": [
        {"name": "is_bug", "type": "yes_no", "probability": 0.962,
         "probabilities": {"yes": 0.962, "no": 0.038}},
        {"name": "team", "type": "choice", "choice": "payments", "confidence": 0.67,
         "probabilities": {"payments": 0.78, "frontend": 0.22}},
        {"name": "urgency", "type": "score", "score": 1.99, "confidence": 0.99,
         "probabilities": {"later": 0.0, "this week": 0.01, "now": 0.99}},
        {"name": "nsfw", "type": "yes_no", "refused": True, "probabilities": {}}]})
    assert text == (
        "OBSERVATION (decide · vl8b over 1 image):\n"
        "- is_bug: P(yes) = 0.962\n"
        "- team: payments, confidence 0.67 — payments 0.780 · frontend 0.220\n"
        "- urgency: score 1.99 on 0..2, confidence 0.99 — [0] later 0.000 · [1] this week "
        "0.010 · [2] now 0.990\n"
        "- nsfw: REFUSED by the model — no answer to this question")


def test_the_retired_renderers_claim_no_live_kind():
    """Or they would shadow a live kind's own wording."""
    assert set(retired.RENDERERS) == {"llm", "decide"}
    assert not set(retired.RENDERERS) & set(KINDS)
