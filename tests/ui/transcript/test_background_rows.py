"""A background call reads as what it is at every step: running, landed, landed unread, abandoned or
cancelled, each in words and a look of its own, on the line a reader scans."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from transcript_page import action, mount, observation, results

_UTIL = {"kind": "util", "background": True, "started_turn": 1}
STARTED = {**_UTIL, "started": True, "handle": "bg1", "brief": "websearch"}
LANDED = {**_UTIL, "name": "websearch", "exit": 0, "stdout": "42 hits", "handle": "bg1"}
UNREAD = {**LANDED, "handle": "bg2", "unread": True}
ABANDONED = {**_UTIL, "handle": "bg3", "abandoned": True, "llm_calls_abandoned": 1}
_CANCELLED = {**_UTIL, "cancelled": True, "had_landed": False, "stopped_work": False}
STOPPED = {**_CANCELLED, "handle": "bg4", "stopped_work": True}
DELIVERY_ONLY = {**_CANCELLED, "kind": "llm", "handle": "bg5"}
CANCELLED_AFTER_LANDING = {**_CANCELLED, "handle": "bg6", "had_landed": True}

ORDINARY = {"kind": "util", "name": "websearch", "exit": 0, "stdout": "42 hits"}

LOOK = """rows => rows.map((s) => { const c = getComputedStyle(s);
  return { edge: c.borderLeftStyle, all: [c.color, c.borderLeftColor, c.borderLeftStyle,
                                          c.backgroundColor].join('|') }; })"""

#: payload -> (the class its state gives the row, what the row says)
STATES = {
    "running": (STARTED, "obs-running", ["⏳", "bg1", "running in the background"]),
    "landed": (LANDED, "obs-ok", ["exit 0"]),
    "landed unread": (UNREAD, "obs-lost", ["NEVER READ", "nothing acted on this result"]),
    "abandoned": (ABANDONED, "obs-lost", ["bg3", "lost"]),
    "stopped": (STOPPED, "obs-cancelled", ["bg4", "CANCELLED", "really stopped"]),
    "delivery stopped": (DELIVERY_ONLY, "obs-cancelled", ["bg5", "CANCELLED", "only its delivery stopped"]),
    "cancelled after it landed": (
        CANCELLED_AFTER_LANDING, "obs-cancelled", ["bg6", "CANCELLED", "already finished"]),
    "an ordinary result": (ORDINARY, "obs-ok", ["exit 0"]),
    "an ordinary non-zero exit": ({"kind": "shell", "exit": 1, "stdout": ""}, "", ["exit 1"]),
}


def test_each_step_of_a_background_call_is_a_row_of_its_own(ui, ui_page):
    """The handle on the line matches a call to its later result. A result that landed in time reads
    as any other, and no row without an exit code makes one up."""
    box = mount(ui, ui_page, results(*(payload for payload, _, _ in STATES.values())))
    rows = box.locator(".obs-collapse")
    expect(rows).to_have_count(len(STATES))
    for i, (name, (payload, state, said)) in enumerate(STATES.items()):
        expect(rows.nth(i)).to_have_class(f"obs-collapse {state}".strip())
        text = rows.nth(i).text_content()
        for words in said:
            assert words in text, (name, words, text)
        assert "undefined" not in text, (name, text)
        if "exit" not in payload:
            assert "exit" not in text.lower(), (name, text)


def test_no_two_endings_of_a_call_read_or_look_alike(ui, ui_page):
    """A transcript is read by its summary lines: a result nothing acted on, or a call that was
    stopped, must not pass for the success beside it, in words or in its look. A dashed edge says
    that there is no verdict yet."""
    box = mount(ui, ui_page, results(STARTED, LANDED, UNREAD, STOPPED, DELIVERY_ONLY,
                                     CANCELLED_AFTER_LANDING))
    lines = box.locator(".obs-collapse > summary")
    # the handle tells two calls apart, not two endings
    said = [re.sub(r"\bbg\d\b", "bg", line) for line in lines.all_text_contents()]
    assert len(set(said)) == len(said), said
    running, landed, unread, stopped, *_ = lines.evaluate_all(LOOK)
    assert len({row["all"] for row in (running, landed, unread, stopped)}) == 4
    assert running["edge"] == "dashed"


@pytest.mark.parametrize(("payload", "words"), [
    ({"kind": "view_image", "files": [{"path": "shot.png", "text": "a red door"}]}, "a red door"),
    ({"kind": "memory_read", "name": "doors", "content": "the door is red"}, "the door is red")],
    ids=["an-image", "a-note"])
def test_an_unread_result_that_is_no_command_output_keeps_its_words(ui, ui_page, payload, words):
    """Nobody read it, but the row still holds it, under the warning."""
    box = mount(ui, ui_page, results({**_UTIL, **payload, "handle": "bg7", "unread": True}))
    row = box.locator(".obs-collapse")
    expect(row).to_contain_text("NEVER READ BY THE RUN")
    expect(row).to_contain_text(words)
    expect(row).not_to_contain_text("undefined")


def test_an_image_read_in_the_background_is_running_and_not_missing(ui, ui_page):
    """Its row has no files yet, which is not the same as there being no image."""
    box = mount(ui, ui_page, results({"kind": "view_image", "background": True, "started": True,
                                      "handle": "bg8", "brief": "shot.png"}))
    row = box.locator(".obs-collapse")
    expect(row).to_contain_text("view_image running in the background as bg8")
    expect(row).not_to_contain_text("no image")


def test_a_kill_names_what_it_ended_by_its_own_kind(ui, ui_page):
    """A handle is a background call and a number is a child run: two namespaces, told apart in the
    action's line and in its result. The result also says whether the work stopped or only its
    delivery did, which is all a model call allows."""
    by_handle = {"kind": "kill", "handle": "bg1", "cancelled": True, "background_kind": "util",
                 "brief": "websearch", "had_landed": False, "stopped_work": True,
                 "in_flight": ["bg2"]}
    kills = [
        ({"handle": "bg1"}, by_handle),
        ({"handle": "bg2"}, {**by_handle, "handle": "bg2", "background_kind": "llm",
                             "brief": "summarise", "stopped_work": False, "in_flight": []}),
        ({"n": 2}, {"kind": "kill", "n": 2, "killed": True, "status": "aborted"})]
    events = [ev for turn, (asked, got) in enumerate(kills, start=1) for ev in (
        {**action(turn), "payload": {"kind": "kill", "say": "ending it", **asked}},
        observation(turn, got))]
    box = mount(ui, ui_page, events)
    briefs = box.locator(".turn .act .muted")
    for i, named in enumerate(("bg1", "bg2", "2")):
        expect(briefs.nth(i)).to_contain_text(named)
    call, model_call, child = box.locator(".obs-collapse").all_text_contents()
    assert "undefined" not in call + model_call + child + "".join(briefs.all_text_contents())
    assert "bg1" in call and "child run" not in call, call
    assert "the work is being stopped" in call and "NOT stopped" not in call, call
    assert "the work is NOT stopped — only its delivery" in model_call, model_call
    assert "child run #2" in child, child
