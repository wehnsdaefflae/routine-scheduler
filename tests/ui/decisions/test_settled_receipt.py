"""The receipt an answered decision leaves (views/decisions/settled-card.js): what was said and what
became of it, and the revision that amends it, through the one route that writes an amendment."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from rsched.core.paths import read_json
from rsched.messages import questions
from ui_helpers import answered_row, held_requests, until

QID = "q-20261202-090000-1"
REVISE = re.compile(rf"/api/questions/{QID}/revise$")
SAID = "1. through the protocol"


def _consume(ui, run: str) -> list[dict]:
    """What a run's boot does: take the answers waiting for it and drop the pending records."""
    return questions.collect_deferred_answers(
        ui.routine_dir("uir"), ui.routine_dir("uir") / "runs" / run / "consumed")


def _receipt(ui, page):
    """Answer one decision on the page and let a run READ the answer, then come back to it: the
    words are gone from the inbox, and the receipt is the only place that still has them."""
    ui.seed_question("uir", QID, "Which way should the receipt render?",
                     default="keep it as it is")
    page.goto(f"{ui.url}/#/questions")
    card = page.locator(".question-item").first
    card.locator("textarea.answer-input").fill(SAID)
    card.get_by_role("button", name="answer", exact=True).click()
    expect(card).to_contain_text("answered")
    until((ui.routine_dir("uir") / "inbox" / f"answer-{QID}.json").exists, what="the answer file")
    assert [pair["answer"] for pair in _consume(ui, "20261202-090500")] == [SAID]
    page.goto(f"{ui.url}/#/questions?view=answered")
    return answered_row(page)


def test_an_answer_a_run_has_read_stays_on_the_page_and_offers_a_revision(ui, ui_page):
    """The words, what became of them and one drawn control: an answer that vanished once a run
    took it could be neither checked nor corrected."""
    settled = _receipt(ui, ui_page)
    surface = settled.locator(".a2-surface")
    expect(surface).to_have_count(1)
    expect(surface.locator(".flow-note")).to_have_count(1)
    expect(surface).to_contain_text(SAID)
    expect(surface).to_contain_text("read by the run that asked")
    expect(settled).to_contain_text("acted on")
    revise = surface.locator("button.a2-node")
    expect(revise).to_have_count(1)
    expect(revise).to_have_text("revise")
    expect(revise).to_be_visible()
    expect(settled.locator(".a2-error")).to_have_count(0)


def test_revising_swaps_the_receipt_for_an_editor_and_back(ui, ui_page):
    """The editor replaces the receipt in the same surface, its box carries the class that sizes it
    and the key its draft is kept under, and cancelling puts the receipt back."""
    settled = _receipt(ui, ui_page)
    settled.get_by_role("button", name="revise").click()
    box = settled.locator(f'textarea.answer-input[data-persist="revise-{QID}"]')
    expect(box).to_have_value(SAID)
    expect(settled.locator(".a2-surface")).to_have_count(1)
    expect(settled.get_by_role("button", name="save revision")).to_have_count(1)
    expect(settled.get_by_role("button", name="cancel")).to_have_count(1)
    expect(settled.get_by_role("button", name="revise")).to_have_count(0)
    expect(settled.locator(".a2-error")).to_have_count(0)
    settled.get_by_role("button", name="cancel").click()
    expect(settled.get_by_role("button", name="revise")).to_have_count(1)
    expect(settled.locator(".a2-surface")).to_contain_text(SAID)


def test_a_saved_revision_waits_for_the_next_run(ui, ui_page):
    """While the save is out the box is still the same element with the text in it and both controls
    that could dispose of it are dead. Saved, the amendment is queued where the next run reads it
    beside its question: a correction no run reads corrects nothing."""
    settled = _receipt(ui, ui_page)
    settled.get_by_role("button", name="revise").click()
    box = settled.locator(f'textarea[data-persist="revise-{QID}"]')
    amended = f"{SAID}\n2. and the receipt too"
    box.fill(amended)
    box.evaluate("(field) => field.setAttribute('data-same-node', 'yes')")
    with held_requests(ui_page, REVISE) as held:
        settled.get_by_role("button", name="save revision").click()
        until(lambda: held, what="the revise POST", page=ui_page)
        expect(settled.locator('textarea[data-same-node="yes"]')).to_have_value(amended)
        expect(settled.get_by_role("button", name="save revision")).to_be_disabled()
        expect(settled.get_by_role("button", name="cancel")).to_be_disabled()
    # written in place by the save, and again by the store's repaint: one statement, two moments
    expect(settled.locator(".a2-surface")).to_contain_text(re.compile(r"→ inbox.*next run"))

    queued = ui.routine_dir("uir") / "inbox" / f"answer-{QID}.json"
    until(lambda: (read_json(queued) or {}).get("revised") is True, what="the queued revision")
    assert read_json(queued)["text"] == amended
    [pair] = _consume(ui, "20261202-100000")
    assert pair["answer"].startswith(amended)
    assert pair["question"] == "Which way should the receipt render?"
