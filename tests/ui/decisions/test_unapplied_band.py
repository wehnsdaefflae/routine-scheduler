"""A decision that was answered while its proposed change is still not live is a state of its own on
the page: choosing an option never submits the patch, so the row waits in the Unapplied band until
the change is applied or dismissed."""

from __future__ import annotations

import json

import pytest
from playwright.sync_api import expect

from ui_helpers import answer_waiting

QUESTION = "Raise the turn budget to 600?"
HEADS = ".q-group-head"


def _answered(ui, text: str = "Ok", **verdict):
    """An answered question that carried a patch; returns the answer's file."""
    ui.seed_question("uir", "q-patch", QUESTION,
                     extra={"config_patch": {"budgets": {"max_turns": 600}}})
    return answer_waiting(ui, "q-patch", text, **verdict)


def test_an_answered_decision_whose_change_is_not_live_waits_in_its_own_band(ui, ui_page):
    """The page says the change is not live instead of filing the row with what is finished. It is
    not asked again: the answer stands, and the row offers the two ways out."""
    _answered(ui, config_patch_applied=False)
    ui_page.goto(f"{ui.url}/#/questions")
    head = ui_page.locator(HEADS, has_text="Unapplied")
    expect(head).to_have_count(1)
    expect(head).to_contain_text("the config change is still not applied")
    expect(ui_page.locator(HEADS, has_text="Settled")).to_have_count(0)

    card = ui_page.locator(".question-item", has_text=QUESTION)
    expect(card).to_be_visible()
    expect(card.locator(".answer-input")).to_have_count(0)
    expect(card.get_by_role("button", name="approve & apply")).to_have_count(1)
    expect(card.locator("[data-dismiss-patch]")).to_have_count(1)


def test_dismissing_the_change_clears_the_band_and_records_the_refusal(ui, ui_page):
    """An answer may be a deliberate refusal, and intent is never read out of its text: the
    refusal is an act on record, which neither counts as applied nor rewrites the words."""
    answer = _answered(ui, "keep it high — re-measure later", config_patch_applied=False)
    ui_page.goto(f"{ui.url}/#/questions")
    ui_page.locator(".question-item", has_text=QUESTION).locator("[data-dismiss-patch]").click()
    expect(ui_page.locator("#toast")).to_contain_text("will not be applied")
    expect(ui_page.locator(HEADS, has_text="Unapplied")).to_have_count(0)

    filed = json.loads(answer.read_text(encoding="utf-8"))
    assert filed["config_patch_dismissed"] is True, filed
    assert filed["config_patch_applied"] is False, filed
    assert filed["text"] == "keep it high — re-measure later", filed


@pytest.mark.parametrize("verdict", [{}, {"config_patch_applied": True}],
                         ids=["nobody-ruled", "applied"])
def test_a_change_that_owes_nothing_is_settled(ui, ui_page, verdict):
    """An applied change owes nothing, and a record without a verdict means nobody ruled on it: the
    band must not reopen the whole history."""
    _answered(ui, **verdict)
    ui_page.goto(f"{ui.url}/#/questions?view=answered")
    expect(ui_page.locator(HEADS, has_text="Settled")).to_have_count(1)
    expect(ui_page.locator(HEADS, has_text="Unapplied")).to_have_count(0)
    card = ui_page.locator(".question-item", has_text=QUESTION)
    expect(card.locator("[data-dismiss-patch]")).to_have_count(0)


def test_the_band_is_counted_and_filterable(ui, ui_page):
    """Every row of the band is answered, so a count of open questions alone would tell the reader
    that nothing waits above a band that does, and leave its filter dead."""
    _answered(ui, config_patch_applied=False)
    ui_page.goto(f"{ui.url}/#/questions")
    expect(ui_page.locator(HEADS, has_text="Unapplied")).to_have_count(1)
    expect(ui_page.locator(".q-count")).to_have_text("1 waits on you")
    ui_page.get_by_label("Filter and sort decisions").click()
    chip = ui_page.get_by_role("button", name="Unapplied 1")
    expect(chip).to_be_visible()
    expect(chip).to_be_enabled()
    expect(ui_page.get_by_role("button", name="All 1")).to_be_visible()

    chip.click()
    expect(ui_page.locator(".question-item", has_text=QUESTION)).to_have_count(1)
    expect(ui_page.locator(".empty")).to_have_count(0)
