"""An answered decision whose work nothing yet shows to have landed keeps a band of its own in the
answered view; a proof that is ABSENT after the work was done is the one alarm, on the main view."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from ui_helpers import answer_waiting

HEADS = ".q-group-head"
SHIP, LEAVE = "a: ship it", "b: leave it"


def _proof(state: str, **extra) -> dict:
    """The per-option proof map an answered record carries, plus any check result."""
    return {SHIP: {"predicate": "release_names_item", "reads": "state/shipped.jsonl",
                   "category": "routine_act", "state": state, **extra},
            LEAVE: {"predicate": "item_row_dropped", "reads": "audit/report.json",
                    "category": "routine_act", "state": "declined"}}


def _decided(ui, **extra) -> None:
    """One decision answered with its first option; `extra` is merged into its record."""
    ui.seed_run("uir", "20260714-070000", "finished")
    ui.seed_question("uir", "q-proof", "Ship the ladder rename?", options=[SHIP, LEAVE],
                     asked="20260714-070000", extra=extra)
    answer_waiting(ui, "q-proof", SHIP)


def test_an_unproven_decision_keeps_its_own_band_and_says_what_is_checked(ui, ui_page):
    """The row is still there and says why. It is not asked again: the answer is on the card with
    the control that revises it."""
    _decided(ui, proof=_proof("in_progress"))
    ui_page.goto(f"{ui.url}/#/questions?view=answered")
    heads = ui_page.locator(HEADS)
    expect(heads).to_have_count(1)
    expect(heads).to_contain_text("Unproven")
    expect(heads).to_contain_text("answered, and nothing yet shows the work landed")
    card = ui_page.locator(".question-item", has_text="ladder rename")
    expect(card).to_be_visible()
    expect(card).to_contain_text(SHIP)
    expect(card.locator("button", has_text="revise")).to_have_count(1)
    expect(card).to_contain_text("release_names_item")


@pytest.mark.parametrize("extra", [{"proof": _proof("positive")}, {}], ids=["proven", "no-proof"])
def test_a_decision_that_owes_no_proof_is_settled(ui, ui_page, extra):
    """A proof that turned up clears the row, and a decision that never had one is not reopened: it
    is a receipt with its answer and the control that revises it."""
    _decided(ui, **extra)
    ui_page.goto(f"{ui.url}/#/questions?view=answered")
    heads = ui_page.locator(HEADS)
    expect(heads).to_have_count(1)
    expect(heads).to_contain_text("Settled")
    card = ui_page.locator(".question-item.answered")
    expect(card).to_have_count(1)
    expect(card).to_contain_text(SHIP)
    expect(card.get_by_role("button", name="revise", include_hidden=True)).to_have_count(1)


def test_an_absent_proof_wears_the_alarm(ui, ui_page):
    """The work was done and its proof is not there, which is unexpected: the one thing on this
    page that is loud about a decision already answered."""
    _decided(ui, proof=_proof("negative", checked_ts="2026-11-08T15:00:00+01:00"))
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item", has_text="ladder rename")
    expect(card).to_be_visible()
    chip = card.locator(".chip.failed")
    expect(chip).to_have_count(1)
    expect(chip).to_contain_text("proof absent")


def test_an_unproven_row_is_not_counted_among_what_waits(ui, ui_page):
    """The operator answered, so nothing here waits on HIM: the page's count, its filter and the
    rail's badge leave the row out, and the link to the answered view says how many there are."""
    _decided(ui, proof=_proof("in_progress"))
    ui_page.goto(f"{ui.url}/#/questions")
    link = ui_page.locator(".q-history-link")
    expect(link).to_contain_text("1 answered")
    expect(link).to_contain_text("1 not shown to have landed yet")
    expect(ui_page.locator(".q-count")).to_have_text("Nothing waits on you.")
    expect(ui_page.locator(".question-item")).to_have_count(0)
    expect(ui_page.locator("#q-badge")).to_be_hidden()
    ui_page.get_by_label("Filter and sort decisions").click()
    expect(ui_page.get_by_role("button", name="All 0")).to_be_visible()
    expect(ui_page.get_by_role("button", name="Unproven 0")).to_have_count(0)
    ui_page.keyboard.press("Escape")

    link.click()
    expect(ui_page.locator(HEADS).nth(0)).to_contain_text("Unproven")
    expect(ui_page.locator(".q-group-count.settled")).to_have_count(1)     # the muted count
    expect(ui_page.locator(".question-item .answer-input")).to_have_count(0)
