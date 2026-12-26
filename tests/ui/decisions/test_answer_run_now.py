"""Answering a deferred question files the answer for the next scheduled run and starts nothing;
"answer & run now" files it AND starts one manual run, because only the operator's click starts one.
"""

from __future__ import annotations

from playwright.sync_api import expect

from rsched.core.paths import read_json
from ui_helpers import until

QID = "q-20260912-120000-1"


def _open(ui, page):
    """The open card of a deferred question, whose asking run is over."""
    ui.seed_question("uir", QID, "Shall I draft the reply?", mode="deferred",
                     options=["Draft it", "Leave it"], default="Wait for the next run")
    page.goto(f"{ui.url}/#/questions")
    card = page.locator(".question-item").first
    expect(card).to_be_visible()
    return card


def _filed(ui) -> dict:
    """The answer on disk, once it is there."""
    path = ui.routine_dir("uir") / "inbox" / f"answer-{QID}.json"
    until(path.exists, what="the answer file")
    return read_json(path)


def test_plain_answer_files_and_fires_nothing(ui, ui_page):
    """The answer waits on disk and no run was started."""
    card = _open(ui, ui_page)
    expect(card.locator("[data-answer-run-now]")).to_have_text("answer & run now")
    card.locator("textarea.answer-input").fill("later is fine")
    card.get_by_role("button", name="answer", exact=True).click()
    expect(card).to_contain_text("answered, queued")
    assert _filed(ui)["text"] == "later is fine"
    assert ui.runner.fired == []


def test_answer_and_run_now_fires_one_manual_run(ui, ui_page):
    """One run, and the record says so, for the receipt to say it too."""
    card = _open(ui, ui_page)
    card.locator("textarea.answer-input").fill("Do it")
    card.locator("[data-answer-run-now]").click()
    expect(card).to_contain_text("answered, run started")
    answer = _filed(ui)
    assert answer["text"] == "Do it"
    assert ui.runner.fired == [("uir", "manual")]
    assert answer["ran_now"]
    ui_page.goto(f"{ui.url}/#/questions?view=answered")
    expect(ui_page.locator(".question-item").first).to_contain_text(
        "answered, run started")


def test_answer_run_now_does_not_claim_a_refused_start(ui, ui_page, monkeypatch):
    """The answer is saved either way; the card must not say a run started when none did."""
    async def refuse_fire(*_args, **_kwargs):
        return None

    monkeypatch.setattr(ui.runner, "fire", refuse_fire)
    card = _open(ui, ui_page)
    card.locator("textarea.answer-input").fill("Save this answer")
    card.locator("[data-answer-run-now]").click()
    expect(card).to_contain_text("answered, queued")
    expect(card).not_to_contain_text("run started")
    answer = _filed(ui)
    assert answer["text"] == "Save this answer"
    assert "ran_now" not in answer
    assert ui.runner.fired == []
    ui_page.goto(f"{ui.url}/#/questions?view=answered")
    expect(ui_page.locator(".question-item").first).to_contain_text("answered, queued")


def test_answer_and_run_now_carries_an_optional_brief(ui, ui_page):
    """A run started by hand may be given one line it answers for instead of its recipe's own goal,
    sent only when it is filled in."""
    card = _open(ui, ui_page)
    card.locator("textarea.answer-input").fill("Do it")
    card.locator("[data-answer-brief]").fill("only draft the reply to the grant office")
    with ui_page.expect_request(lambda r: r.url.endswith(f"/api/questions/{QID}/answer")) as sent:
        card.locator("[data-answer-run-now]").click()
    body = sent.value.post_data_json
    assert body["run_now"] is True
    assert body["brief"] == "only draft the reply to the grant office"
    expect(card).to_contain_text("answered, run started")


def test_a_run_now_click_that_sent_nothing_does_not_arm_the_next_answer(ui, ui_page):
    """Pressed on an empty box the button files nothing, and the plain answer sent afterwards must
    not start a run nobody asked for."""
    card = _open(ui, ui_page)
    card.locator("[data-answer-run-now]").click()
    card.locator("textarea.answer-input").fill("later is fine")
    card.get_by_role("button", name="answer", exact=True).click()
    expect(card).to_contain_text("answered, queued")
    assert ui.runner.fired == []
