"""A card the ASKING routine took back, rendered in a real browser (F943)."""

import pytest
from playwright.sync_api import expect

from ui_helpers import answered_row, visible_toast

pytestmark = pytest.mark.ui


def _withdraw(ui, ui_page, qid: str, verb: str, body: dict, slug: str = "uir"):
    """Post the withdrawal the way the asking routine's run does — through the API."""
    return ui_page.evaluate(
        "async ([qid, verb, body]) => {"
        " const m = await import('/static/data/api.js');"
        " return m.api(`/api/questions/${qid}/${verb}`, { method: 'POST', body });"
        " }", [qid, verb, body])


def test_a_retracted_card_shows_the_reason_in_place_of_an_answer_box(ui, ui_page):
    """The defect, through the page: the stale card is gone from the open set, and what the
    operator reads where it was is WHY it was withdrawn — not a second card for one matter."""
    ui.seed_question("uir", "q-wd1", "Should we rebuild the exporter?")
    ui_page.goto(f"{ui.url}/#/questions")
    expect(ui_page.locator(".question-item")).to_contain_text("rebuild the exporter")

    _withdraw(ui, ui_page, "q-wd1", "retract",
              {"reason": "the log line it rested on was my own test fixture"})
    ui_page.reload()
    expect(ui_page.locator(".question-item")).to_have_count(0)     # gone from what waits …

    ui_page.goto(f"{ui.url}/#/questions?view=answered")            # … and kept as history
    settled = answered_row(ui_page)
    expect(settled.locator("summary")).to_contain_text("retracted by the routine")
    expect(settled.locator("summary")).to_contain_text("my own test fixture")
    # no answer was ever given, so nothing may offer to amend one — and the open card's
    # answer box must be gone, or the page invites an answer to a question that is not there
    expect(settled.get_by_role("button", name="revise")).to_have_count(0)
    expect(ui_page.locator('textarea[data-persist="answer-q-wd1"]')).to_have_count(0)
    expect(settled.locator(".chip.ok")).to_have_count(0)        # not "answered, queued"


def test_a_superseded_card_names_the_question_that_is_live_now(ui, ui_page):
    """One live card per matter: the folded one stays as history and says where the matter
    went, the way a folded report's card names the report that took it over."""
    ui.seed_question("uir", "q-old", "Raise the budget to 600?")
    ui.seed_question("uir", "q-new", "Raise the budget to 450?")
    ui_page.goto(f"{ui.url}/#/questions")
    expect(ui_page.locator(".question-item")).to_have_count(2)

    _withdraw(ui, ui_page, "q-old", "supersede",
              {"by": "q-new", "reason": "450 is what the measurement supports"})
    ui_page.reload()

    # the carrier is still an OPEN card, answerable
    open_card = ui_page.locator(".question-item:not(.answered)")
    expect(open_card).to_have_count(1)
    expect(open_card).to_contain_text("Raise the budget to 450?")
    # and the folded one reads as history, naming its carrier
    ui_page.goto(f"{ui.url}/#/questions?view=answered")
    folded = answered_row(ui_page)
    expect(folded.locator("summary")).to_contain_text("superseded by q-new")


def test_a_withdrawn_card_is_not_counted_among_what_waits_on_the_operator(ui, ui_page):
    """The page's own "does anything need me?" answer: a withdrawn card is history, so the count
    sentence says nothing waits and the card is one of the answered."""
    ui.seed_question("uir", "q-wd3", "An ordinary question?")
    ui_page.goto(f"{ui.url}/#/questions")
    expect(ui_page.locator(".q-count")).to_have_text("1 waits on you")

    _withdraw(ui, ui_page, "q-wd3", "retract", {"reason": "premise gone"})
    ui_page.reload()

    expect(ui_page.locator(".q-count")).to_have_text("Nothing waits on you.")
    expect(ui_page.locator(".q-history-link")).to_contain_text("1 answered")


def test_the_rails_badge_leaves_a_withdrawn_card_out_while_history_is_open(ui, ui_page):
    """The answered view brings settled rows into the store the badge reads, a withdrawn one among
    them, carrying no answer: it is history there too, and only the open card is counted."""
    ui.seed_question("uir", "q-wd5", "Taken back?")
    ui.seed_question("uir", "q-wd6", "Still open?")
    ui_page.goto(f"{ui.url}/#/questions")
    badge = ui_page.locator("#q-badge")
    expect(badge).to_have_text("2")

    _withdraw(ui, ui_page, "q-wd5", "retract", {"reason": "premise gone"})
    ui_page.goto(f"{ui.url}/#/questions?view=answered")
    ui_page.reload()
    expect(answered_row(ui_page)).to_contain_text("Taken back?")
    expect(badge).to_have_text("1")


def test_a_withdrawn_card_offers_no_apply_for_the_change_it_proposed(ui, ui_page):
    """A card taken back takes no further act: approving its patch would PATCH the config first and
    only then be refused, leaving a live change on record nowhere."""
    ui.seed_question("uir", "q-wd4", "Raise the turn budget to 600?",
                     extra={"config_patch": {"budgets": {"max_turns": 600}}})
    ui_page.goto(f"{ui.url}/#/questions")
    expect(ui_page.get_by_role("button", name="approve & apply")).to_have_count(1)

    _withdraw(ui, ui_page, "q-wd4", "retract", {"reason": "premise gone"})
    ui_page.goto(f"{ui.url}/#/questions?view=answered")
    settled = answered_row(ui_page)
    expect(settled).to_contain_text("Raise the turn budget to 600?")
    expect(settled.locator("[data-config-proposal]")).to_have_count(0)
    expect(settled.get_by_role("button", name="approve & apply")).to_have_count(0)


def test_answering_a_card_withdrawn_meanwhile_takes_the_card_away(ui, ui_page):
    """While an answer is typed the page holds its repaint back, so a card withdrawn in that time is
    still on screen. The refused answer must not leave its buttons standing for another try."""
    ui.seed_question("uir", "q-wd5", "Should we rebuild the exporter?")
    ui_page.goto(f"{ui.url}/#/questions")
    box = ui_page.locator('textarea[data-persist="answer-q-wd5"]')
    box.fill("yes, rebuild it")
    _withdraw(ui, ui_page, "q-wd5", "retract", {"reason": "premise gone"})
    ui_page.wait_for_timeout(500)
    expect(box).to_have_value("yes, rebuild it")        # nobody took it from under the typing

    box.press("Enter")
    expect(visible_toast(ui_page)).to_contain_text("was withdrawn")
    expect(ui_page.locator(".question-item")).to_have_count(0)
    expect(ui_page.locator(".q-count")).to_have_text("Nothing waits on you.")
