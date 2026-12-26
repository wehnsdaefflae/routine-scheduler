"""The line `rsched run-once` prints per transcript event: every event type has one, and it holds
what a reader needs (the names, numbers and outcomes), whatever its layout.
"""

import pytest

from rsched.cli.render import render_event
from rsched.runs.transcript import EVENT_TYPES


def _acted(**payload) -> str:
    return render_event({"type": "assistant_action", "turn": 7, "payload": {"say": "s", **payload}})


def _observed(**payload) -> str:
    return render_event({"type": "observation", "payload": payload})


def test_every_transcript_event_type_renders_a_line():
    """An event the renderer does not know falls back to its bare name; no type of the vocabulary
    may."""
    for t in EVENT_TYPES:
        line = render_event({"type": t, "payload": {}})
        assert line and line.strip() != f"· {t}", t


def test_an_unknown_event_type_is_named_and_never_dropped():
    assert "no_such_event" in render_event({"type": "no_such_event", "payload": {}})


def test_the_header_names_the_run_and_its_model():
    line = render_event({"type": "header", "run_id": "radar:20260715-070000",
                          "orchestrator": {"endpoint": "openrouter", "model": "glm-5.2"}})
    assert "radar:20260715-070000" in line and "openrouter:glm-5.2" in line


def test_an_action_names_its_turn_what_the_run_said_and_what_it_acts_on():
    line = _acted(kind="write_file", say="Recording the result.", path="state/out.md", content="x")
    assert all(part in line for part in ("7", "Recording the result.", "write_file",
                                         "state/out.md"))


@pytest.mark.parametrize(("payload", "named"), [
    ({"kind": "util", "name": "websearch", "args": ["climate", "--json"]},
     ["websearch", "climate --json"]),
    ({"kind": "child", "label": "research", "workflow": "general-task", "prompt": "P"},
     ["research", "general-task"]),
    ({"kind": "ask_user", "question": "Ship it?", "mode": "blocking"}, ["Ship it?"]),
    ({"kind": "finish", "status": "partial"}, ["finish", "partial"]),
    ({"kind": "kill", "handle": "bg1"}, ["bg1"]),
    ({"kind": "kill", "n": 2}, ["#2"]),
    ({"kind": "memory_read", "name": "sources"}, ["memory_read: sources"]),
    ({"kind": "memory_read", "args": ["rate", "limit"]}, ["memory_read: rate limit"]),
], ids=["util", "child", "ask", "finish", "kill-handle", "kill-child", "memory-note",
        "memory-search"])
def test_an_action_names_its_own_subject(payload, named):
    """A kill and a memory read have two addressings each; neither ever reads as "None"."""
    line = _acted(**payload)
    assert all(part in line for part in named), line
    assert "None" not in line


@pytest.mark.parametrize(("payload", "said"), [
    ({"kind": "util", "name": "websearch", "exit": 0}, ["exit 0"]),
    ({"kind": "util", "name": "ghost", "missing": True}, ["missing"]),
    ({"kind": "write_util", "name": "adder", "pending_approval": True}, ["pending approval"]),
    ({"kind": "write_util", "name": "adder", "declined": True}, ["declined"]),
    ({"kind": "write_util", "name": "adder", "selftest_ok": True}, ["selftest ok"]),
    ({"kind": "write_util", "name": "adder", "selftest_ok": False}, ["selftest failed"]),
    ({"kind": "child", "rejected": True, "reason": "parallel cap"}, ["REJECTED"]),
    ({"kind": "child", "n": 3}, ["#3"]),
    ({"kind": "child", "mode": "sequential", "n": 2, "started": True}, ["#2", "sequential"]),
    ({"kind": "child", "mode": "sequential", "rejected": True, "reason": "cap"}, ["cap"]),
    ({"kind": "wait", "finished": [{"n": 1, "status": "ok"}]}, ["#1:ok"]),
    ({"kind": "wait", "finished": [], "timed_out": True}, ["timeout"]),
    ({"kind": "wait", "finished": [], "timed_out": False}, ["nothing new"]),
    ({"kind": "write_file", "path": "scripts/render.py",
      "then_script": {"kind": "script", "name": "render", "exit": 1}},
     ["then_script render: exit 1"]),
    ({"kind": "edit_file", "error": "anchor not found", "then_script_skipped": "..."},
     ["then_script not run"]),
    ({"kind": "read_file", "path": "f"}, ["read_file"]),
])
def test_an_observation_says_how_it_went(payload, said):
    line = _observed(**payload)
    assert all(part in line for part in said), line


@pytest.mark.parametrize(("event", "payload", "said"), [
    ("question", {"mode": "blocking", "question": "Which city?"}, ["blocking", "Which city?"]),
    ("answer", {"text": "yes, go"}, ["yes, go"]),
    ("user_injection", {"text": "also the moon"}, ["also the moon"]),
    ("error", {"where": "schema", "message": "not a valid action"},
     ["schema", "not a valid action"]),
    ("compaction", {"before_chars": 90000, "after_chars": 12000}, ["90000", "12000"]),
    ("finish", {"status": "ok", "summary": "all done"}, ["ok", "all done"]),
    ("oversight_failed", {"error": "KeyError: 'rung'"}, ["oversight failed", "KeyError: 'rung'"]),
    ("refusal", {"where": "main", "model": "m1", "message": "I can't help with that"},
     ["refusal", "m1", "can't help"]),
    ("refusal", {"where": "operator", "turn": 3, "model": "m1", "takeover_model": "unc",
                 "message": "I would rather not"}, ["operator", "unc takes over"]),
    ("stopping_update", {"met": ["g1"], "judged": {"d1": "met", "g1": "met"}, "disputed": ["d1"]},
     ["d1 met", "g1", "disputed"]),
    ("stopping_update", {"goal_reached": True}, ["finish line"]),
    ("stages_skipped", {"declared": ["gather", "write"], "entered": ["write"],
                        "skipped": ["gather"]}, ["gather", "skipped"]),
    ("child_end", {"n": 2, "label": "research", "mode": "parallel", "status": "ok", "turns": 5},
     ["child", "#2", "ok", "5 turns"]),
])
def test_an_event_line_carries_its_content(event, payload, said):
    line = render_event({"type": event, "payload": payload})
    assert all(part in line for part in said), line


def test_a_child_run_is_one_noun_and_its_mode_a_marker():
    started = {mode: render_event({"type": "child_start", "payload": {
        "n": 1, "label": "step1", "mode": mode, "workflow": "general-task"}})
        for mode in ("sequential", "parallel")}
    for line in started.values():
        assert all(part in line for part in ("child", "step1", "general-task"))
        assert "subtask" not in line and "subrun" not in line
    assert started["sequential"] != started["parallel"]
