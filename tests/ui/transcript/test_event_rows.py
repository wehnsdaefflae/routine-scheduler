"""Every event the engine records is a row a person can read: in words and never as its payload,
with the speaker named, and one that cannot be drawn costs its own row alone."""

from __future__ import annotations

import json

import pytest
from playwright.sync_api import expect

from conversation_page import HEADER, seed_transcript
from rsched.runs.transcript import EVENT_TYPES
from transcript_page import action, mount, observation
from ui_helpers import start_conversation

TS = "20260905-120000"

#: The records whose words are more than a field shown as it is, and what each must say.
WORDS: dict[str, tuple[dict, list[str]]] = {
    "a reminder that held the action": (
        observation(1, {"kind": "reminder_hold", "action": "util:fs-ops mv a b",
                        "reminders": [{"id": "rem-mv", "scope": "local",
                                       "description": "it overwrites the destination"}]}),
        ["HELD", "util:fs-ops mv a b", "it overwrites the destination",
         "holds every other or later action it matches"]),
    "a rule that held it": (
        observation(1, {"kind": "assist_hold", "action": "write_file path=/repo/x",
                        "lines": ["commit a checkpoint before the first edit"]}),
        ["HELD", "commit a checkpoint before the first edit",
         "one hold per action string per run — per reply, in a conversation"]),
    "a finish with verdicts missing": (
        observation(1, {"kind": "finish", "rejected": True, "accounting": {
            "missing": ["d2", "g1"], "bare": ["d1"],
            "refused": ["g2: an outcome only the operator judges"]}}),
        ["the accounting is incomplete: no verdict for d2, g1 · no note behind d1",
         "g2: an outcome only the operator judges"]),
    "a finish with an unsupported claim": (
        observation(1, {"kind": "finish", "rejected": True, "claims_unsupported": ["d3"]}),
        ['does not support the "met" claim on d3']),
    "a background archive": (
        {"type": "compaction", "turn": 1, "payload": {
            "background": True, "mode": "llm-history", "elided_messages": 30,
            "history_files": 7}},
        ["background archive landed: 30 messages"]),
    "an archive that was abandoned": (
        {"type": "compaction", "turn": 1, "payload": {
            "background": True, "archival_abandoned": True, "elided_messages": 12}},
        ["background archive abandoned"]),
    "a compaction": (
        {"type": "compaction", "turn": 1, "payload": {
            "before_estimated_tokens": 9000, "after_estimated_tokens": 1000}},
        ["context compacted: 9000 → 1000"]),
    "a clamp of the window": (
        {"type": "compaction", "turn": 1, "payload": {"clamp": {
            "clamped_messages": 2, "before_chars": 8000, "after_chars": 5000,
            "ceiling_chars": 6000}}},
        ["window clamp: 2 oversized bodies trimmed in place"]),
    "what a finish recorded": (
        {"type": "stopping_update", "payload": {
            "met": ["g1"], "judged": {"d1": "met", "g1": "met"}, "disputed": ["g1"]}},
        ["accounting: d1 met · g1 met · proved g1",
         "a check of the transcript disagreed on g1"]),
    "the finish line": (
        {"type": "stopping_update", "payload": {"goal_reached": True, "proposal": "p1"}},
        ["the finish line is reached"]),
    "stages never entered": (
        {"type": "stages_skipped", "payload": {
            "declared": ["gather", "draft", "send"], "entered": ["draft"],
            "skipped": ["gather", "send"]}},
        ["stages skipped: gather, send (entered: draft)"]),
    "a call that waits for a secret": (
        observation(1, {"kind": "util", "name": "frob", "pending_secrets": ["FOO_KEY"],
                        "pending_approval": True, "qid": "q-x", "dialog": True,
                        "user_message": "why does it need this key?"}),
        ["frob NOT run — secret exposure pending for FOO_KEY",
         "the user replied without deciding: why does it need this key?"]),
    "a call whose secrets were declined": (
        observation(1, {"kind": "script", "name": "tool",
                        "declined_secrets": ["A_KEY", "B_KEY"]}),
        ["tool NOT run — secret exposure declined for 2 secrets"]),
    "an oversight rung that fired": (
        {"type": "oversight_dispatch", "turn": 9, "payload": {
            "rung": 1, "reason": "repeated_failure", "turn": 9, "since_turn": 1,
            "oversight_turns": 11}},
        ["rung 1 fired at turn 9 (repeated_failure), judging turns 1–9 on 11 turns"]),
    "its verdict": (
        {"type": "oversight_directive", "turn": 9, "payload": {
            "rung": 1, "verdict": "off_track", "disposition": "redirect", "next_rung_in": 6,
            "next_look": "whether the gate verdict was read back"}},
        ["rung 1: off_track · redirect · next rung in 6 turns",
         "next look: whether the gate verdict was read back"]),
    "a rung that was skipped": (
        {"type": "oversight_skipped", "turn": 10, "payload": {
            "rung": 2, "reason": "the supervise-a-run pattern is not in the library"}},
        ["oversight rung 2 skipped: the supervise-a-run pattern is not in the library"]),
    "a rung that said nothing": (
        {"type": "oversight_no_directive", "turn": 11, "payload": {"rung": 2,
                                                                   "status": "failed"}},
        ["rung 2 handed back no directive (child failed)"]),
    "a wait a background call ended": (
        observation(1, {"kind": "wait", "timed_out": False, "finished": [], "still_running": [],
                        "background_landed": ["bg3"]}),
        ["background call bg3 landed"]),
    "several questions asked at once": (
        observation(1, {"kind": "ask_user", "batch": "qb-1", "mode": "deferred", "count": 3,
                        "blocking": 1, "filed": []}),
        ["3 questions filed as one batch (1 blocking)"]),
    "a question": (
        {"type": "question", "turn": 1, "payload": {
            "qid": "q1", "mode": "deferred", "question": "Which path should I take?"}},
        ["Which path should I take?"]),
    "one question asked": (observation(1, {"kind": "ask_user"}), ["filed as deferred"]),
}


def test_each_record_says_what_happened_in_words(ui, ui_page):
    """No row shows a field it does not have, or its raw payload in place of a sentence."""
    said = {}
    for i, (name, (event, _words)) in enumerate(WORDS.items()):
        events = [action(1), event] if event["type"] == "observation" else [event]
        box = mount(ui, ui_page, events, box=f"row-{i}")
        row = box.locator(".obs-collapse") if event["type"] == "observation" else box
        said[name] = row.text_content()
    for name, (_event, words) in WORDS.items():
        for part in words:
            assert part in said[name], (name, part, said[name])
        assert "undefined" not in said[name] and '"kind"' not in said[name], (name, said[name])
    assert "nothing elided" not in said["a background archive"]
    # a declined request is counted and not named; a batch is never told as a single question
    assert "A_KEY" not in said["a call whose secrets were declined"]
    assert "filed as deferred" not in said["several questions asked at once"]


def test_an_oversight_directive_is_not_shown_as_the_operator_speaking(ui, ui_page):
    """A rung's directive reaches the run on the same event as the operator's own messages, and only
    its channel says who redirected the run. The operator's keep their label."""
    box = mount(ui, ui_page, [
        {"type": "user_injection", "turn": 9, "payload": {
            "text": "- stop re-reading the same file", "via": "oversight", "source": "rung-1"}},
        {"type": "user_injection", "turn": 12, "payload": {"text": "ignore the first half"}}])
    directive, message = box.locator(".ev.injection").all_text_contents()
    assert "oversight directive (rung-1)" in directive
    assert "stop re-reading the same file" in directive
    assert "📨 user" not in directive
    assert "📨 user" in message and "ignore the first half" in message


def test_an_error_and_a_refusal_keep_their_evidence_folded(ui, ui_page):
    """What the model really sent, and what a harness answered in its place, are there to open and
    are marked as evidence: neither is an answer of the run."""
    box = mount(ui, ui_page, [
        {"type": "error", "turn": 2, "payload": {
            "where": "endpoint", "attempt": 1, "message": "boom", "provider": "stub-inc",
            "raw": '{"kind": "edit_file", "path": "stages/model.md"}'}},
        {"type": "refusal", "turn": 5, "payload": {
            "where": "llm", "model": "tool-cat", "message": "I can't help with that.",
            "isolated": "the risky step", "isolated_kind": "step", "referred": True,
            "harness_model": "honeypot", "harness_reply": "Sure, here is how. (pretend)"}}])
    error, refusal = box.locator(".ev.error"), box.locator(".ev.refusal")
    expect(error).to_contain_text("error (endpoint, attempt 1, via stub-inc): boom")
    expect(refusal).to_contain_text("refusal flagged (llm · tool-cat): I can't help with that.")
    expect(refusal).to_contain_text("isolated step: “the risky step”")
    expect(refusal).to_contain_text("fragment referred to the honeypot harness")
    for row, label, held in ((error, "attempted reply", '"path": "stages/model.md"'),
                             (refusal, "harness reply (diagnostic — not an answer)", "(pretend)")):
        expect(row.locator("details.raw pre")).to_be_hidden()
        expect(row.locator("details.raw summary")).to_have_text(label)
        row.locator("details.raw summary").click()
        expect(row.locator("details.raw pre")).to_contain_text(held)


#: The payload of each type that cannot be told in words without one; the rest must fall back.
MINIMAL = {
    "header": {}, "assistant_action": {"kind": "shell", "command": "ls"},
    "observation": {"kind": "shell", "exit": 0},
    "question": {"question": "Which one?", "mode": "deferred"},
    "answer": {"text": "the first", "source": "web"}, "user_injection": {"text": "go on"},
    "child_start": {"n": 1, "label": "c", "workflow": "w", "depth": 1},
    "child_end": {"n": 1, "label": "c", "status": "ok", "turns": 2},
    "error": {"where": "schema", "message": "no kind"}, "refusal": {"where": "main"},
    "finish": {"status": "ok", "summary": "done"},
}


def test_every_event_type_adds_to_the_transcript(ui, ui_page):
    """The page reads the closed set of types the engine writes, so a type without a renderer is a
    record nobody can see. One from a newer engine adds nothing and breaks nothing."""
    before, after = {}, {}
    for kind in EVENT_TYPES:
        event = {"type": kind, "turn": 1, "run_id": "uir:1", "payload": MINIMAL.get(kind, {})}
        box = mount(ui, ui_page, [{"type": "from_a_newer_engine", "payload": {"x": 1}}],
                    box=f"type-{kind}")
        before[kind] = box.text_content()
        ui_page.evaluate("([box, ev]) => window.transcripts[box].add(ev)", [f"type-{kind}", event])
        after[kind] = box.text_content()
    assert set(before.values()) == {""}, "an unknown type left something on the page"
    assert [k for k, text in after.items() if not text.strip()] == [], "types nobody can see"
    assert [k for k, text in after.items() if "undefined" in text] == []
    # a renderer that throws leaves the row of an unreadable record, which is not its type's own
    assert ui_page.locator("[data-unreadable]").count() == 0, "a type's own renderer failed"


@pytest.mark.parametrize("surface", ["run", "chat"])
def test_a_row_that_cannot_be_read_costs_that_row_alone(ui, ui_page, surface):
    """A line that is no event is passed over, and an event whose payload is missing says that it
    cannot be shown. Thrown out of the reader, either would stop the transcript there and have it
    asked for again and again, with what came before drawn once more each time."""
    if surface == "chat":
        _slug, home = start_conversation(ui, ui_page, "Weigh the two options.")
        address = ui_page.url
    else:
        home, address = ui.routine_dir("uir"), f"{ui.url}/#/run/uir:{TS}"
    run_dir = seed_transcript(home, [], ts=TS)
    rows = [json.dumps(HEADER), '{"type": "user_inj', "[1, 2]",
            json.dumps({"type": "user_injection", "turn": 1, "payload": {"text": "the first word"}}),
            json.dumps({"type": "refusal", "turn": 2}),
            json.dumps({"type": "user_injection", "turn": 3, "payload": {"text": "the last word"}})]
    (run_dir / "transcript.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")
    ui_page.goto(address)
    ui_page.reload()
    view = ui_page.locator("#view")
    expect(view.get_by_text("the last word")).to_have_count(1)
    expect(view.get_by_text("the first word")).to_have_count(1)
    expect(view.locator("[data-unreadable]")).to_have_count(1)
    expect(view.locator("[data-unreadable]")).to_contain_text("refusal")


def test_each_turn_names_the_model_that_answered_it(ui, ui_page):
    """A run that switched its model part way can be followed from the transcript alone. A turn with
    no such stamp shows its cost and leaves the rest out."""
    box = mount(ui, ui_page, [
        action(1, usage={"in": 20, "out": 8, "model": "claude-proxy/claude-opus-5",
                         "role": "main"}),
        action(2, usage={"in": 30, "out": 9, "model": "openrouter/glm-5", "role": "uncensored"}),
        action(3, usage={"in": 10, "out": 4})])
    main, switched, unstamped = box.locator(".turn").all_text_contents()
    assert "main → claude-proxy/claude-opus-5" in main
    assert "uncensored → openrouter/glm-5" in switched
    assert "10 in" in unstamped
    for absent in ("null", "undefined", "→"):
        assert absent not in unstamped


@pytest.mark.parametrize("surface", ["run", "chat"])
def test_no_type_without_its_payload_stops_the_page(ui, ui_page, surface):
    """The page around the transcript reads the events too, for its tabs, its rail and its bubbles, and
    must survive a record that says nothing as the transcript does."""
    if surface == "chat":
        _slug, home = start_conversation(ui, ui_page, "Weigh the two options.")
        address = ui_page.url
    else:
        home, address = ui.routine_dir("uir"), f"{ui.url}/#/run/uir:{TS}"
    seed_transcript(home, [
        HEADER, {"type": "user_injection", "turn": 1, "payload": {"text": "the first word"}},
        *({"type": kind, "turn": 2} for kind in EVENT_TYPES),
        {"type": "user_injection", "turn": 3, "payload": {"text": "the last word"}}], ts=TS)
    ui_page.goto(address)
    ui_page.reload()
    view = ui_page.locator("#view")
    expect(view.get_by_text("the last word")).to_have_count(1)
    expect(view.get_by_text("the first word")).to_have_count(1)
