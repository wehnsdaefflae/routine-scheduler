"""A question that carries a config change is decided where it was asked: its row in the chat and in
a run's transcript holds the same proposal and apply control as the Decisions page
(components/decisions/inline-questions.js)."""

from __future__ import annotations

import json

import pytest
from playwright.sync_api import expect

from conversation_page import HEADER, RUN_TS, seed_transcript
from rsched.core.paths import atomic_write_json, read_json
from ui_helpers import round_trip, start_conversation, stored_config, until

QID = "q-20260827-100000-1"
QUESTION = "Raise the digest's turn budget?"
APPLY = "approve & apply"
PATCH = {"config_patch": {"budgets": {"max_turns": 120}}, "config_target": "uir"}


def _asked(ui, page, surface: str, **record):
    """One deferred question asked on `surface`; returns the asker's directory and the question's
    row. The transcript event says what the engine writes there, and only the filed record, which
    `record` is merged into, holds the change."""
    if surface == "chat":
        slug, home = start_conversation(ui, page, "Read my newsletters and digest them.")
        address, row = "", ".msg.question-msg"
    else:
        slug, home = "uir", ui.routine_dir("uir")
        address, row = f"{ui.url}/#/run/uir:{RUN_TS}", ".ev.question"
    asked = {"qid": QID, "mode": "deferred", "question": QUESTION, "options": [],
             "type": "question"}
    atomic_write_json(home / "questions" / "pending" / f"{QID}.json",
                      {**asked, "asked": RUN_TS, **record})
    seed_transcript(home, [HEADER, {"type": "question", "turn": 1, "payload": asked}],
                    run_id=f"{slug}:{RUN_TS}")
    if address:
        page.goto(address)
    else:
        page.reload()
    bubble = page.locator(row)
    expect(bubble).to_contain_text(QUESTION)
    return home, bubble


def _turns(ui) -> int | None:
    return stored_config(ui).get("budgets", {}).get("max_turns")


@pytest.mark.parametrize("surface", ["chat", "run"])
def test_the_change_is_applied_where_the_question_was_asked(ui, ui_page, surface):
    """The row shows the whole change and whose it is, says that an answer does not apply it, and
    its one control does: the target's config moves, the receipt stands in the row, the asking run
    is told, and no form is left to answer a decided question with."""
    home, row = _asked(ui, ui_page, surface, **PATCH)
    expect(row).to_contain_text("max_turns")
    expect(row).to_contain_text("answering never applies it")
    row.get_by_role("button", name=APPLY).click()
    expect(row).to_contain_text("the config change was applied")
    expect(row.locator("[data-answer-form]")).to_have_count(0)
    until(lambda: _turns(ui) == 120, what="the patch applied from the row")
    record = home / "inbox" / f"answer-{QID}.json"
    until(record.is_file, what="the answer the asking run reads")
    assert read_json(record)["config_patch_applied"] is True


def test_an_answer_in_words_takes_the_control_away_and_applies_nothing(ui, ui_page):
    """The answered question waits on the Decisions page with its change still to be taken: a
    control left in the row would file a second answer."""
    _home, row = _asked(ui, ui_page, "chat", **PATCH)
    expect(row.get_by_role("button", name=APPLY)).to_be_visible()
    row.locator("textarea").fill("Not yet.")
    row.get_by_role("button", name="answer", exact=True).click()
    expect(row).to_contain_text("✅ answered: Not yet.")
    expect(row.get_by_role("button", name=APPLY)).to_have_count(0)
    assert _turns(ui) != 120


@pytest.mark.parametrize("surface", ["chat", "run"])
def test_a_reply_in_a_dialog_leaves_the_question_open_and_the_answer_settles_it(ui, ui_page,
                                                                                 surface):
    """An ask-back is a reply to the question and not its answer, so the form stays for the one that
    comes; the answer, wherever it was given, takes the form away."""
    home, _row = _asked(ui, ui_page, surface)
    path = home / "runs" / RUN_TS / "transcript.jsonl"
    asked = path.read_text(encoding="utf-8")
    dialog = {"type": "answer", "turn": 1, "payload": {
        "qid": QID, "source": "web", "text": "Which digest?", "intermediate": True}}
    path.write_text(asked + json.dumps(dialog) + "\n", encoding="utf-8")
    ui_page.reload()
    root = ui_page.locator("#view")
    expect(root.locator(".ev.answer")).to_contain_text("Which digest?")
    expect(root.locator("[data-answer-form] textarea")).to_be_visible()

    final = {"type": "answer", "turn": 1, "payload": {
        "qid": QID, "source": "web", "text": "The weekly one."}}
    path.write_text(asked + "".join(json.dumps(e) + "\n" for e in (dialog, final)),
                    encoding="utf-8")
    ui_page.reload()
    expect(root.locator(".ev.answer")).to_have_count(2)
    expect(root.locator("[data-answer-form] textarea")).to_have_count(0)


@pytest.mark.parametrize("other_change", [False, True], ids=["no-change", "anothers-change"])
def test_a_question_without_a_change_of_its_own_offers_none(ui, ui_page, other_change):
    """Every other question grows no control. A question id is made from its run's start and turn,
    so a routine that started in the same second can hold the same one: its change is not this
    question's."""
    if other_change:
        ui.seed_question("uir", QID, "Another routine's question", extra=PATCH)
    with ui_page.expect_response(lambda r: r.url.endswith("/api/questions")):
        _home, row = _asked(ui, ui_page, "chat")
    round_trip(ui_page)
    expect(row.locator("textarea")).to_be_visible()
    expect(row.get_by_role("button", name=APPLY)).to_have_count(0)
