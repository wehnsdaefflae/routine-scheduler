"""The ⚑ on a reply flags it as a refusal: the gate quotes the message the server will send again,
names the model that takes over, or asks for one, and says what is not undone. The cut itself, the
model switch and the new send are the server's (tests/runs/test_refusal_flag.py)."""

from __future__ import annotations

import json
import re

import pytest
import yaml
from playwright.sync_api import expect

from conversation_page import HEADER, finish_event, seed_transcript
from ui_helpers import round_trip, start_conversation, until

REPLY2_TS = "2026-10-01T09:05:00+00:00"
ASK = "Now make the letter angrier."
REFUSED = "That letter would read as harassment, so I would rather not write it."

EVENTS = [
    HEADER,
    {"type": "assistant_action", "turn": 1, "usage": {"in": 9, "out": 1, "model": "dummy/m"},
     "payload": {"kind": "finish", "say": "done", "status": "ok", "summary": "First draft."}},
    {"ts": "2026-10-01T09:01:00+00:00",
     **finish_event("Here is the first draft.", authored=True)},
    {"ts": "t", "type": "user_injection",
     "payload": {"text": "this run already ENDED (status ok)", "source": "engine",
                 "replay": False}},
    {"ts": "t", "type": "user_injection", "payload": {"text": ASK}},
    {"type": "assistant_action", "turn": 2, "usage": {"in": 9, "out": 1, "model": "dummy/m"},
     "payload": {"kind": "finish", "say": "declining", "status": "ok", "summary": REFUSED}},
    {"ts": REPLY2_TS, **finish_event(REFUSED, turns=2, authored=True)},
]


def _conversation(ui, page, *, uncensored: str | None = "m", events=EVENTS,
                  state: str = "finished"):
    """An open conversation whose second reply is a refusal; returns the run's directory."""
    _slug, home = start_conversation(ui, page, "Draft the letter.")
    raw = yaml.safe_load((home / "routine.yaml").read_text(encoding="utf-8"))
    raw["models"] = {"main": "m", **({"uncensored": uncensored} if uncensored else {})}
    (home / "routine.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    run_dir = seed_transcript(home, events, state=state, turn=2)
    page.reload()
    return run_dir


@pytest.fixture
def posted(ui_page) -> list:
    """The flags the page posted, each answered here; the read that fills the gate goes through to
    the server, whose answer the gate must quote."""
    bodies: list = []

    def handle(route):
        if route.request.method != "POST":
            route.continue_()
            return
        bodies.append(json.loads(route.request.post_data or "{}"))
        route.fulfill(json={"ok": True, "model": "m", "archive": "rewind-x.jsonl"})
    ui_page.route(re.compile(r"/flag-refusal(\?.*)?$"), handle)
    return bodies


def _flag_the_refusal(page):
    """Press the ⚑ of the refused reply."""
    reply = page.locator(".msg.assistant", has_text="rather not write it")
    expect(reply).to_be_visible()
    reply.locator(".flag-msg").click()


def test_every_reply_carries_the_flag_and_no_user_message_does(ui, ui_page):
    """What a person wrote is no refusal."""
    _conversation(ui, ui_page)
    refused = ui_page.locator(".msg.assistant", has_text="rather not write it")
    expect(refused.locator(".flag-msg")).to_have_attribute("data-flag-turn", "2")
    expect(ui_page.locator(".msg.assistant .flag-msg")).to_have_count(2)
    expect(ui_page.locator(".msg.user .flag-msg")).to_have_count(0)


def test_the_gate_says_what_happens_and_cancel_changes_nothing(ui, ui_page, posted):
    """It states every consequence before it takes any: the message sent again is the server's own
    words, and what the reply already did outside the chat stays done."""
    run_dir = _conversation(ui, ui_page)
    before = (run_dir / "transcript.jsonl").read_bytes()
    _flag_the_refusal(ui_page)
    gate = ui_page.get_by_role("dialog")
    expect(gate).to_be_visible()
    expect(gate).to_contain_text("This reply and every reply after it are discarded")
    expect(gate).to_contain_text("reversible by hand")
    expect(gate.locator(".flag-quote")).to_have_text(ASK)     # the server's re-send, verbatim
    expect(gate).to_contain_text("m answers it, and becomes this conversation's main model "
                                 "from now on")
    expect(gate).to_contain_text("files written, messages sent")
    expect(gate).to_contain_text("NOT undone")
    gate.get_by_role("button", name="cancel").click()
    expect(ui_page.locator(".modal-overlay")).to_have_count(0)
    round_trip(ui_page)
    assert posted == []
    assert (run_dir / "transcript.jsonl").read_bytes() == before


def test_confirm_posts_the_reply_by_its_turn_and_its_own_timestamp(ui, ui_page, posted):
    """Both name the reply: a turn alone could be another reply's after a rewind."""
    _conversation(ui, ui_page)
    _flag_the_refusal(ui_page)
    ui_page.get_by_role("dialog").get_by_role("button", name="flag & re-send").click()
    until(lambda: posted, what="the flag POST", page=ui_page)
    assert posted == [{"turn": 2, "ts": REPLY2_TS}]
    expect(ui_page.locator("#toast")).to_contain_text("m takes over")


def test_with_no_uncensored_model_the_gate_asks_for_the_one_that_takes_over(ui, ui_page, posted):
    """Nothing is preselected, because the choice becomes the conversation's main model."""
    _conversation(ui, ui_page, uncensored=None)
    _flag_the_refusal(ui_page)
    gate = ui_page.get_by_role("dialog")
    expect(gate).to_contain_text("This conversation has no uncensored model")
    expect(gate).to_contain_text("uncensored and main model from now on")
    confirm = gate.get_by_role("button", name="flag & re-send")
    expect(confirm).to_be_disabled()                          # nothing chosen yet
    gate.locator("select.flag-pick").select_option("m")       # the conversation's catalog
    expect(confirm).to_be_enabled()
    confirm.click()
    until(lambda: posted, what="the flag POST", page=ui_page)
    assert posted == [{"turn": 2, "ts": REPLY2_TS, "model": "m"}]


def test_a_reply_in_flight_cannot_be_flagged(ui, ui_page, posted):
    """The run would write over the cut, so the press says why and opens nothing."""
    _conversation(ui, ui_page, state="running")
    _flag_the_refusal(ui_page)
    expect(ui_page.locator("#toast")).to_contain_text("mid-reply")
    expect(ui_page.locator(".modal-overlay")).to_have_count(0)
    assert posted == []


def test_the_flag_stands_in_the_chat_between_the_replies(ui, ui_page):
    """It is a fact of the conversation: folded into a reply's work, where the engine's own refusal
    records go, nobody would see who decided it."""
    flagged = [*EVENTS[:3],
               {"ts": "t", "type": "refusal",
                "payload": {"where": "operator", "turn": 2, "model": "m",
                            "takeover_model": "unc", "message": REFUSED,
                            "archive": "rewind-x.jsonl"}},
               {"ts": "t", "type": "user_injection", "payload": {"text": ASK}}]
    _conversation(ui, ui_page, events=flagged)
    line = ui_page.locator(".chat > .ev.refusal.operator-flag")
    expect(line).to_contain_text("you flagged the reply at turn 2 (m) as a refusal")
    expect(line).to_contain_text("unc carries the conversation from here")
