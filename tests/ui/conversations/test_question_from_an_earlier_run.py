"""A question a conversation still owes an answer to is in the conversation, whichever of its runs
asked it. A conversation is resumed in place and the thread shows the newest run, so a question
left open by an earlier one had a card on the Decisions page and nothing where the person sits."""

from __future__ import annotations

from playwright.sync_api import expect

from conversation_page import HEADER, RUN_TS, finish_event, seed_transcript
from rsched.core.paths import atomic_write_json, read_json
from ui_helpers import start_conversation, until
from ui_shots import shoot

EARLIER_TS = "20260827-090000"      # before RUN_TS, so it is the OLDER run


def _ask(home, qid: str, text: str, ts: str, slug: str) -> dict:
    q = {"qid": qid, "mode": "deferred", "question": text, "options": [], "type": "text",
         "asked": ts, "routine": slug}
    atomic_write_json(home / "questions" / "pending" / f"{qid}.json", q)
    return q


def _resumed_with_an_open_question(ui, page):
    """A conversation of two runs: the older asked a question nobody has answered."""
    slug, home = start_conversation(ui, page, "Weigh these four things.")
    q = _ask(home, "q-old", "Which supplier should the report lead with?", EARLIER_TS, slug)
    seed_transcript(home, [HEADER, {"type": "question", "turn": 1, "payload": q},
                           finish_event(turns=1)],
                    ts=EARLIER_TS, run_id=f"{slug}:{EARLIER_TS}", state="finished", turn=1)
    seed_transcript(home, [HEADER, finish_event(turns=1)],
                    ts=RUN_TS, run_id=f"{slug}:{RUN_TS}", state="finished", turn=1)
    page.reload()
    return home, page.locator(".msg.question-msg")


def test_a_question_left_open_by_an_earlier_run_is_answerable_in_the_thread(ui, ui_page):
    """It is the conversation's question, not that run's: it stands in the chat with its form."""
    home, bubble = _resumed_with_an_open_question(ui, ui_page)
    expect(bubble).to_contain_text("Which supplier should the report lead with?")
    box = bubble.locator("textarea")
    expect(box).to_be_visible()
    shoot(ui_page, "question-from-earlier-run")
    box.fill("Northwind")
    box.press("Control+Enter")
    expect(bubble).to_contain_text("✅ answered: Northwind")
    path = home / "inbox" / "answer-q-old.json"
    until(path.is_file, what="the answer file")
    assert read_json(path)["text"] == "Northwind"


def test_a_question_of_the_shown_run_is_not_drawn_twice(ui, ui_page):
    """The store lists it AND the transcript carries its event: one bubble, not two."""
    slug, home = start_conversation(ui, ui_page, "Pick one.")
    q = _ask(home, "q-now", "Which one?", RUN_TS, slug)
    seed_transcript(home, [HEADER, {"type": "question", "turn": 1, "payload": q},
                           finish_event(turns=1)],
                    ts=RUN_TS, run_id=f"{slug}:{RUN_TS}", state="finished", turn=1)
    ui_page.reload()
    bubble = ui_page.locator(".msg.question-msg")
    expect(bubble).to_contain_text("Which one?")
    expect(bubble).to_have_count(1)
