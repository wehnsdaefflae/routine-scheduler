"""A decision names another by its id: every card shows its own, and a named one is a link that
lands on it (views/decisions/refs.js)."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from viewports import WIDE

NAMED = "q-20260714-020004-37"
CORRECTION = "q-20260714-024939-59"
GONE = "q-20260101-000000-1"


def _seed(ui):
    """A decision and the correction that names it, beside one that is gone."""
    ui.seed_question("uir", NAMED, "**`uir` can still edit its own recipe.**\n\nRemove it?",
                     options=["Remove write_recipe"], asked="20260714-020004")
    ui.seed_question("uir", CORRECTION,
                     f"## Please DECLINE `{NAMED}` and click this instead\n\n"
                     f"Its payload does not remove the action. (The older {GONE} is gone.)",
                     options=["Remove the permission"], asked="20260714-024939")


def test_every_card_shows_its_qid_and_a_named_qid_reads_as_the_card(ui, ui_page):
    """The link says which routine asked and what about, and an id the page does not hold stays
    text: a dead link is worse than none."""
    _seed(ui)
    ui_page.set_viewport_size(WIDE)
    ui_page.goto(f"{ui.url}/#/questions")
    expect(ui_page.locator(f'.question-item [data-qid="{NAMED}"]')).to_have_text(NAMED)
    expect(ui_page.locator(f'.question-item [data-qid="{CORRECTION}"]')).to_have_text(CORRECTION)

    card = ui_page.locator(".question-item", has=ui_page.locator(f'[data-qid="{CORRECTION}"]'))
    link = card.locator(f'.q-text a.q-ref[data-qref="{NAMED}"]')
    expect(link).to_contain_text(NAMED)
    expect(link).to_contain_text("uir:")
    expect(link).to_contain_text("can still edit its own recipe")
    assert link.get_attribute("href") == f"#/questions?focus={NAMED}"
    # a qid the page does not hold stays text, never a dead link
    missing = card.locator(".q-text .q-ref-missing")
    expect(missing).to_have_text(GONE)
    assert card.locator(f'a[data-qref="{GONE}"]').count() == 0


def test_a_qid_link_lands_on_the_card_it_names(ui, ui_page):
    """Following it brings the named card into view and marks it."""
    _seed(ui)
    ui_page.set_viewport_size(WIDE)
    ui_page.goto(f"{ui.url}/#/questions")
    ui_page.locator(f'a.q-ref[data-qref="{NAMED}"]').click()
    expect(ui_page).to_have_url(re.compile(rf"focus={NAMED}$"))
    target = ui_page.locator(".question-item", has=ui_page.locator(f'[data-qid="{NAMED}"]'))
    expect(target).to_have_class(re.compile(r"\bref-flash\b"))
    expect(target).to_be_in_viewport()


def test_an_ordinary_cards_body_links_its_report_ids_but_not_d_or_f(ui, ui_page):
    """A proposal cites the reports it came from, on the page where the reader can least look them
    up. A bare `D14` or `F63` stays text outside the maintenance record's own voice, where it is
    ordinary prose more often than an item."""
    ui.seed_question("uir", NAMED, "Folds R4231; D14 and F63 are untouched.",
                     options=["Build it"], asked="20260714-020004")
    ui_page.set_viewport_size(WIDE)
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item", has=ui_page.locator(f'[data-qid="{NAMED}"]'))
    expect(card.locator('.q-text a.ref-link[data-ref="R4231"]')).to_have_count(1)
    assert card.locator(".q-text a.ref-link").count() == 1
    expect(card.locator(".q-text")).to_contain_text("D14 and F63 are untouched")


def test_a_replacement_and_the_card_it_names_point_at_each_other(ui, ui_page):
    """The replacement says that accepting it withdraws the named card, and the named card says it
    needs no decline: the two halves the operator reads."""
    ui.seed_question("uir", NAMED, "the original card", options=["Remove write_recipe"],
                     asked="20260714-020004")
    ui.seed_question("uir", CORRECTION, "the corrected card", options=["Remove the permission"],
                     asked="20260714-024939", extra={"supersedes": [NAMED]})
    ui_page.set_viewport_size(WIDE)
    ui_page.goto(f"{ui.url}/#/questions")

    replacement = ui_page.locator(".question-item",
                                  has=ui_page.locator(f'[data-qid="{CORRECTION}"]'))
    note = replacement.locator(".q-supersede")
    expect(note).to_contain_text("replaces")
    expect(note).to_contain_text(f"accepting this card withdraws {NAMED}")
    expect(note.locator(f'a.q-ref[data-qref="{NAMED}"]')).to_contain_text("uir:")

    named = ui_page.locator(".question-item", has=ui_page.locator(f'[data-qid="{NAMED}"]'))
    warn = named.locator(".q-supersede")
    expect(warn).to_contain_text("would replace this card")
    expect(warn).to_contain_text("needs no decline")
    expect(warn.locator(f'a.q-ref[data-qref="{CORRECTION}"]')).to_contain_text("the corrected")
