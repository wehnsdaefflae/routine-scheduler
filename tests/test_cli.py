"""CLI helpers: render_event (transcript event → console line for `rsched run-once`) and
parse_model_overrides (--model kind=name). Driven with plain dicts — no engine, no network.
Assertions target information content (what a reader needs on the line), not exact layout."""

import pytest

from rsched.cli.render import render_event
from rsched.cli.run import parse_model_overrides

# ---------------------------------------------------------------- render_event


def test_render_header_names_run_and_orchestrator():
    line = render_event({"type": "header", "run_id": "radar:20260715-070000",
                          "orchestrator": {"endpoint": "openrouter", "model": "glm-5.2"}})
    assert "radar:20260715-070000" in line and "openrouter:glm-5.2" in line


def test_render_assistant_action_carries_turn_say_and_kind_brief():
    line = render_event({"type": "assistant_action", "turn": 7,
                          "payload": {"kind": "write_file", "say": "Recording the result.",
                                      "path": "state/out.md", "content": "x"}})
    assert "7" in line and "Recording the result." in line
    assert "write_file" in line and "state/out.md" in line

    util_line = render_event({"type": "assistant_action", "turn": 1,
                               "payload": {"kind": "util", "say": "s", "name": "websearch",
                                           "args": ["climate", "--json"]}})
    assert "websearch" in util_line and "climate --json" in util_line

    spawn_line = render_event({"type": "assistant_action", "turn": 2,
                                "payload": {"kind": "child", "say": "s", "label": "research",
                                            "workflow": "general-task", "prompt": "P"}})
    assert "research" in spawn_line and "general-task" in spawn_line

    ask_line = render_event({"type": "assistant_action", "turn": 3,
                              "payload": {"kind": "ask_user", "say": "s",
                                          "question": "Ship it?", "mode": "blocking"}})
    assert "Ship it?" in ask_line

    fin_line = render_event({"type": "assistant_action", "turn": 4,
                              "payload": {"kind": "finish", "say": "s", "status": "partial"}})
    assert "finish" in fin_line and "partial" in fin_line


def test_render_a_kill_names_whichever_namespace_it_addressed():
    """One kill action, TWO namespaces (D176 option (a)): `n` a sub-workflow, `handle` a
    background call. Reading `n` for both printed "#None" for every handle-addressed kill — the
    terminal half of F723, whose console half rendered "sub-workflow #undefined terminated"."""
    handle = render_event({"type": "assistant_action", "turn": 5,
                            "payload": {"kind": "kill", "say": "s", "handle": "bg1"}})
    assert "bg1" in handle, handle
    assert "None" not in handle, handle

    number = render_event({"type": "assistant_action", "turn": 6,
                            "payload": {"kind": "kill", "say": "s", "n": 2}})
    assert "#2" in number, number


def test_render_observation_variants():
    assert "exit 0" in render_event({"type": "observation", "payload": {
        "kind": "util", "name": "websearch", "exit": 0}})
    assert "missing" in render_event({"type": "observation", "payload": {
        "kind": "util", "name": "ghost", "missing": True}})

    wu = {"kind": "write_util", "name": "adder"}
    assert "pending approval" in render_event(
        {"type": "observation", "payload": {**wu, "pending_approval": True}})
    assert "declined" in render_event(
        {"type": "observation", "payload": {**wu, "declined": True}})
    assert "selftest ok" in render_event(
        {"type": "observation", "payload": {**wu, "selftest_ok": True}})
    assert "selftest failed" in render_event(
        {"type": "observation", "payload": {**wu, "selftest_ok": False}})

    assert "REJECTED" in render_event({"type": "observation", "payload": {
        "kind": "child", "rejected": True, "reason": "parallel cap"}})
    assert "#3" in render_event({"type": "observation", "payload": {"kind": "child", "n": 3}})
    sub = render_event({"type": "observation",
                         "payload": {"kind": "child", "mode": "sequential", "n": 2, "started": True}})
    assert "#2" in sub and "sequential" in sub
    assert "cap" in render_event({"type": "observation", "payload": {
        "kind": "child", "mode": "sequential", "rejected": True, "reason": "cap"}})

    waited = render_event({"type": "observation", "payload": {
        "kind": "wait", "finished": [{"n": 1, "status": "ok"}]}})
    assert "#1:ok" in waited
    assert "timeout" in render_event({"type": "observation", "payload": {
        "kind": "wait", "finished": [], "timed_out": True}})
    assert "nothing new" in render_event({"type": "observation", "payload": {
        "kind": "wait", "finished": [], "timed_out": False}})

    # a write that carried its script says what the script returned, or that it never ran
    assert "then_script render: exit 1" in render_event({"type": "observation", "payload": {
        "kind": "write_file", "path": "scripts/render.py",
        "then_script": {"kind": "script", "name": "render", "exit": 1}}})
    assert "then_script not run" in render_event({"type": "observation", "payload": {
        "kind": "edit_file", "error": "anchor not found", "then_script_skipped": "…"}})

    # any other observation kind still renders a line naming the kind
    assert "read_file" in render_event({"type": "observation",
                                         "payload": {"kind": "read_file", "path": "f"}})


def test_render_dialog_and_lifecycle_events():
    q = render_event({"type": "question",
                       "payload": {"mode": "blocking", "question": "Which city?"}})
    assert "blocking" in q and "Which city?" in q
    assert "yes, go" in render_event({"type": "answer", "payload": {"text": "yes, go"}})
    assert "also the moon" in render_event({"type": "user_injection",
                                             "payload": {"text": "also the moon"}})
    err = render_event({"type": "error",
                         "payload": {"where": "schema", "message": "not a valid action"}})
    assert "schema" in err and "not a valid action" in err
    comp = render_event({"type": "compaction",
                          "payload": {"before_chars": 90000, "after_chars": 12000}})
    assert "90000" in comp and "12000" in comp
    fin = render_event({"type": "finish", "payload": {"status": "ok", "summary": "all done"}})
    assert "ok" in fin and "all done" in fin


def test_render_child_events_name_mode_and_outcome():
    """D241: ONE noun — a child run — and the MODE is what varies. A renderer that said
    "subtask" for a sequential child and "subrun" for a parallel one made the scheduling look
    like two kinds of thing, which is the confusion the decision ends."""
    seq = render_event({"type": "child_start", "payload": {
        "n": 1, "label": "step1", "mode": "sequential", "workflow": "general-task"}})
    assert "child" in seq and "step1" in seq and "general-task" in seq
    assert "subtask" not in seq and "subrun" not in seq
    par = render_event({"type": "child_start", "payload": {
        "n": 2, "label": "research", "mode": "parallel", "workflow": "general-task"}})
    assert "child" in par and "subtask" not in par and "subrun" not in par
    assert seq != par       # the mode still shows, in the marker rather than in a second noun
    end = render_event({"type": "child_end", "payload": {
        "n": 2, "label": "research", "mode": "parallel", "status": "ok", "turns": 5}})
    assert "#2" in end and "ok" in end and "5 turns" in end


def test_every_transcript_event_type_renders_a_line():
    """The CLI is a third reader of the vocabulary (CLAUDE.md: extend the tuple and its readers
    together). `refusal`, `stopping_update` and `stages_skipped` printed NOTHING, so a run-once
    watcher never saw a refusal flagged, the finish's accounting or the stages it skipped."""
    from rsched.runs.transcript import EVENT_TYPES

    for t in EVENT_TYPES:
        line = render_event({"type": t, "payload": {}})
        assert line and line.strip() != f"· {t}", t       # a line of its own, not the fallback


def test_a_broken_oversight_rung_says_what_broke():
    line = render_event({"type": "oversight_failed", "payload": {"error": "KeyError: 'rung'"}})
    assert "oversight failed" in line and "KeyError: 'rung'" in line


def test_a_memory_read_names_the_note_or_what_it_searched_for():
    """The kind has two addressings; a search carries no `name`, and never reads as "None"."""
    named = render_event({"type": "assistant_action", "turn": 1,
                          "payload": {"kind": "memory_read", "name": "sources"}})
    assert "memory_read: sources" in named
    searched = render_event({"type": "assistant_action", "turn": 2,
                             "payload": {"kind": "memory_read", "args": ["rate", "limit"]}})
    assert "memory_read: rate limit" in searched and "None" not in searched


def test_render_the_finish_notices():
    ref = render_event({"type": "refusal", "payload": {
        "where": "main", "model": "m1", "message": "I can't help with that"}})
    assert "refusal" in ref and "m1" in ref and "can't help" in ref
    flagged = render_event({"type": "refusal", "payload": {
        "where": "operator", "turn": 3, "model": "m1", "takeover_model": "unc",
        "message": "I would rather not"}})
    assert "operator" in flagged and "unc takes over" in flagged
    acct = render_event({"type": "stopping_update", "payload": {
        "met": ["g1"], "judged": {"d1": "met", "g1": "met"}, "disputed": ["d1"]}})
    assert "d1 met" in acct and "g1" in acct and "disputed" in acct
    assert "finish line" in render_event({"type": "stopping_update",
                                           "payload": {"goal_reached": True}})
    skipped = render_event({"type": "stages_skipped", "payload": {
        "declared": ["gather", "write"], "entered": ["write"], "skipped": ["gather"]}})
    assert "gather" in skipped and "skipped" in skipped


def test_render_an_unknown_event_type_plainly_never_drops_it():
    assert "no_such_event" in render_event({"type": "no_such_event", "payload": {}})


# ------------------------------------------------------- parse_model_overrides


def test_parse_model_overrides_accepts_every_role():
    out = parse_model_overrides(["main=opus", "tool_call=fast", "uncensored=raw"])
    assert out == {"main": "opus", "tool_call": "fast", "uncensored": "raw"}
    assert parse_model_overrides([]) == {}
    assert parse_model_overrides(None) == {}
    # a repeated role: the last value wins (argparse append order)
    assert parse_model_overrides(["main=a", "main=b"]) == {"main": "b"}


def test_parse_model_overrides_rejects_junk():
    for bad in ("main", "=opus", "main=", "flavor=opus"):
        with pytest.raises(SystemExit):
            parse_model_overrides([bad])
