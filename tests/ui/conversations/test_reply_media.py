"""Media in BOTH directions inside a conversation (R4352). A reply shows the picture it wrote
rather than naming the file, and a question is answered with a photograph of the thing being
asked about — delivered the way a message's attachment is."""

from __future__ import annotations

import json

from playwright.sync_api import expect

from conversation_page import HEADER, finish_event, seed_transcript
from transcript_page import PNG
from ui_helpers import start_conversation, until
from ui_shots import shoot

SHOWS_A_PICTURE = """Here is the chart you asked for.

![the throughput chart](artifacts/chart.png)

It levels off after the fourth week."""


def _replied(ui, page, summary: str):
    """A conversation whose one reply is `summary`, with a real PNG among its deliverables."""
    _slug, home = start_conversation(ui, page, "Chart the throughput.")
    (home / "artifacts").mkdir(exist_ok=True)
    (home / "artifacts" / "chart.png").write_bytes(PNG)
    seed_transcript(home, [HEADER, finish_event(summary, turns=1)], turn=1)
    page.reload()
    return home


def test_a_reply_shows_the_picture_it_names(ui, ui_page):
    """"The back and forth with the image names is unbearable" — so the reply renders the file,
    fetched through the authed route an <img src> cannot carry a token on."""
    _replied(ui, ui_page, SHOWS_A_PICTURE)
    bubble = ui_page.locator(".msg.assistant")
    expect(bubble).to_be_visible()
    img = bubble.locator("img.md-img")
    expect(img).to_be_visible()
    assert img.evaluate("el => [el.src.startsWith('blob:'), el.naturalWidth]") == [True, 1]
    assert "![the throughput chart]" not in bubble.inner_text()
    shoot(ui_page, "reply-with-a-picture")


def test_a_reply_naming_a_file_that_is_gone_says_which_one(ui, ui_page):
    """Never a blank where a picture was promised: the reader is told the file, and why."""
    _replied(ui, ui_page, "Here:\n\n![the chart](artifacts/missing.png)")
    said = ui_page.locator(".msg.assistant .faint.small", has_text="not shown")
    expect(said).to_be_visible()
    expect(said).to_contain_text("artifacts/missing.png")


def test_a_question_in_the_thread_is_answered_with_a_photograph(ui, ui_page, tmp_path):
    """"I need to be able to respond to decisions with an attachment." The file is stored under
    the conversation's own `attachments/`, where the run's own reads resolve it, and the answer
    record the engine consumes names it."""
    _slug, home = start_conversation(ui, ui_page, "Which socket is it?")
    seed_transcript(home, [
        HEADER,
        {"type": "question", "turn": 1, "payload": {
            "qid": "q-socket", "question": "Which socket is it?", "mode": "deferred",
            "options": []}},
        finish_event("Tell me which one.", turns=1),
    ], turn=1)
    # the engine's own record of that question, which is what the answer route answers
    pending = home / "questions" / "pending"
    pending.mkdir(parents=True, exist_ok=True)
    (pending / "q-socket.json").write_text(json.dumps({
        "qid": "q-socket", "question": "Which socket is it?", "options": [],
        "mode": "deferred", "type": "question", "asked": "20260827-100000"}), encoding="utf-8")
    ui_page.reload()

    shot = tmp_path / "socket.png"
    shot.write_bytes(PNG)
    bubble = ui_page.locator(".msg.question-msg")
    expect(bubble).to_be_visible()
    bubble.locator("input[type=file]").set_input_files(str(shot))
    expect(bubble.locator(".attach-chip")).to_have_count(1)
    bubble.get_by_role("button", name="answer", exact=True).click()

    # the answer waits in the inbox for the run, naming the file it carried
    answer = home / "inbox" / "answer-q-socket.json"
    until(answer.is_file, what="the answer the file rode on", page=ui_page)
    record = json.loads(answer.read_text(encoding="utf-8"))
    rels = record.get("attachments") or []
    assert len(rels) == 1 and rels[0].startswith("attachments/")
    assert rels[0].endswith("-socket.png")
    assert (home / rels[0]).read_bytes() == PNG
