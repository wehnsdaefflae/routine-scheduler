"""A question asked in a conversation is answerable where it was asked, in the chat, and an answer
given anywhere settles it there (components/decisions/inline-questions.js)."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from conversation_page import HEADER, RUN_TS, seed_transcript
from rsched.core.paths import append_jsonl, atomic_write_json, read_json
from ui_helpers import held_requests, round_trip, start_conversation, until

QID = "q-chat"
ANSWER = re.compile(rf"/api/questions/{QID}/answer$")


def _ask(ui, page, *, mode: str, options: tuple[str, ...] = ()):
    """A conversation whose live run asked one question; returns its directory and the question's
    bubble. A blocking one parks the run, whose pinned panel then holds the full form."""
    slug, home = start_conversation(ui, page, "Pick a color for the report.")
    question = {"qid": QID, "mode": mode, "question": "Which color should the report use?",
                "options": list(options), "type": "text", "asked": RUN_TS}
    atomic_write_json(home / "questions" / "pending" / f"{QID}.json", question)
    blocks = mode == "blocking"
    seed_transcript(home, [HEADER, {"type": "question", "turn": 1, "payload": question}],
                    run_id=f"{slug}:{RUN_TS}", state="waiting_user" if blocks else "running",
                    question=question if blocks else None)
    page.reload()
    bubble = page.locator(".msg.question-msg")
    expect(bubble).to_contain_text("Which color should the report use?")
    return home, bubble


def _answered(home) -> str:
    path = home / "inbox" / f"answer-{QID}.json"
    until(path.is_file, what="the answer file")
    return read_json(path)["text"]


def test_a_blocking_question_has_its_buttons_in_the_chat_and_one_full_form(ui, ui_page):
    """The reader of a followed chat is away from the pinned panel, so the one-click answers stand
    under the question; the typed answer has ONE place, the panel. One press answers once, however
    fast it is repeated."""
    home, bubble = _ask(ui, ui_page, mode="blocking", options=("red", "blue"))
    expect(ui_page.locator(".panel.warn textarea")).to_have_count(1)
    expect(bubble.locator("textarea")).to_have_count(0)
    expect(bubble.locator("button.a2-node")).to_have_count(2)
    with held_requests(ui_page, ANSWER) as held:
        bubble.get_by_role("button", name="blue").dblclick()
        until(lambda: held, what="the answer POST", page=ui_page)
        round_trip(ui_page)
        assert len(held) == 1, "one double click sent the answer twice"
        expect(bubble.get_by_role("button", name="red")).to_be_disabled()
    expect(bubble).to_contain_text("✅ answered: blue")
    expect(bubble.locator("button.a2-node")).to_have_count(0)
    assert _answered(home) == "blue"


def test_a_blocking_question_without_options_is_answered_in_the_panel_alone(ui, ui_page):
    """There is nothing to press, and a second text field would be a second full form."""
    _home, bubble = _ask(ui, ui_page, mode="blocking")
    expect(ui_page.locator(".panel.warn textarea")).to_have_count(1)
    expect(bubble.locator("[data-answer-form]")).to_have_count(0)


def test_a_deferred_question_is_answered_in_the_chat(ui, ui_page):
    """No panel is pinned for it, so the question's own bubble holds the whole form."""
    home, bubble = _ask(ui, ui_page, mode="deferred")
    box = bubble.locator("textarea")
    expect(box).to_have_attribute("placeholder", "answer… (Ctrl+Enter sends)")
    box.fill("teal")
    box.press("Control+Enter")
    expect(bubble).to_contain_text("✅ answered: teal")
    expect(bubble.locator("textarea")).to_have_count(0)
    assert _answered(home) == "teal"


def test_a_refused_answer_is_shown_and_can_be_sent_again(ui, ui_page):
    """A failure leaves the form standing with its text, says what went wrong and frees the
    controls: swallowed, it would read as an answer."""
    _home, bubble = _ask(ui, ui_page, mode="deferred")
    ui_page.route(ANSWER, lambda route: route.fulfill(status=500,
                                                      json={"detail": "the inbox is full"}))
    box = bubble.locator("textarea")
    box.fill("teal")
    send = bubble.get_by_role("button", name="answer", exact=True)
    send.click()
    expect(ui_page.locator("#toast.err")).to_contain_text("the inbox is full")
    expect(send).to_be_enabled()
    expect(box).to_have_value("teal")


def test_an_answer_given_elsewhere_settles_the_question_in_the_chat(ui, ui_page):
    """The run records the answer it was given on another page: the form goes, because a second
    answer could only be refused."""
    home, bubble = _ask(ui, ui_page, mode="deferred")
    expect(bubble.locator("textarea")).to_be_visible()
    append_jsonl(home / "runs" / RUN_TS / "transcript.jsonl",
                 {"type": "answer", "turn": 1, "payload": {"qid": QID, "text": "teal"}})
    expect(ui_page.locator(".ev.answer")).to_contain_text("you answered: teal")
    expect(bubble.locator("[data-answer-form]")).to_have_count(0)
