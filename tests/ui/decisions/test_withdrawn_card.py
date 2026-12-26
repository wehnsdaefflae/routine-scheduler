"""A card the ASKING routine took back: it leaves what waits on the operator, stays as history with
the reason in place of an answer, and takes no further act."""

from __future__ import annotations

from playwright.sync_api import expect

from ui_helpers import answered_row, round_trip, visible_toast


def _withdraw(page, qid: str, verb: str = "retract", **body):
    """Take `qid` back the way the asking routine's run does: through the API."""
    return page.evaluate("""async ([qid, verb, body]) => {
        const { api } = await import('/static/data/api.js');
        return api(`/api/questions/${qid}/${verb}`, { method: 'POST', body });
    }""", [qid, verb, {"reason": "premise gone", **body}])


def test_a_retracted_card_shows_the_reason_in_place_of_an_answer(ui, ui_page):
    """Gone from what waits and kept as history. Nobody answered it, so nothing offers to amend an
    answer: that would put words in the operator's mouth."""
    ui.seed_question("uir", "q-gone", "Should we rebuild the exporter?")
    ui_page.goto(f"{ui.url}/#/questions")
    expect(ui_page.locator(".question-item")).to_contain_text("rebuild the exporter")
    expect(ui_page.locator(".q-count")).to_have_text("1 waits on you")

    _withdraw(ui_page, "q-gone", reason="the log line it rested on was my own test fixture")
    ui_page.reload()
    expect(ui_page.locator(".q-count")).to_have_text("Nothing waits on you.")
    expect(ui_page.locator(".q-history-link")).to_contain_text("1 answered")
    expect(ui_page.locator(".question-item")).to_have_count(0)

    ui_page.goto(f"{ui.url}/#/questions?view=answered")
    settled = answered_row(ui_page)
    expect(settled.locator("summary")).to_contain_text("retracted by the routine")
    expect(settled.locator("summary")).to_contain_text("my own test fixture")
    expect(settled.locator(".a2-surface")).to_have_count(1)
    expect(settled.locator(".a2-surface")).to_contain_text("retracted by the routine that asked")
    expect(settled.locator(".a2-error")).to_have_count(0)
    expect(settled.get_by_role("button", name="revise")).to_have_count(0)
    expect(ui_page.locator('textarea[data-persist="answer-q-gone"]')).to_have_count(0)
    expect(settled.locator(".chip.ok")).to_have_count(0)        # not "answered, queued"


def test_a_superseded_card_names_the_question_that_is_live_now(ui, ui_page):
    """One live card per matter: the folded one stays as history and says where the matter went."""
    ui.seed_question("uir", "q-old", "Raise the budget to 600?")
    ui.seed_question("uir", "q-new", "Raise the budget to 450?")
    ui_page.goto(f"{ui.url}/#/questions")
    expect(ui_page.locator(".question-item")).to_have_count(2)

    _withdraw(ui_page, "q-old", "supersede", by="q-new")
    ui_page.reload()
    open_card = ui_page.locator(".question-item:not(.answered)")
    expect(open_card).to_have_count(1)
    expect(open_card).to_contain_text("Raise the budget to 450?")
    ui_page.goto(f"{ui.url}/#/questions?view=answered")
    expect(answered_row(ui_page).locator("summary")).to_contain_text("superseded by q-new")


def test_the_rails_badge_leaves_a_withdrawn_card_out_while_history_is_open(ui, ui_page):
    """The answered view brings settled rows into the store the badge reads, and a withdrawn one
    carries no answer: it is history there too, and only the open card is counted."""
    ui.seed_question("uir", "q-gone", "Taken back?")
    ui.seed_question("uir", "q-open", "Still open?")
    ui_page.goto(f"{ui.url}/#/questions")
    badge = ui_page.locator("#q-badge")
    expect(badge).to_have_text("2")

    _withdraw(ui_page, "q-gone")
    ui_page.goto(f"{ui.url}/#/questions?view=answered")
    ui_page.reload()
    expect(answered_row(ui_page)).to_contain_text("Taken back?")
    expect(badge).to_have_text("1")


def test_a_withdrawn_card_offers_no_apply_for_the_change_it_proposed(ui, ui_page):
    """Approving its patch would change the config first and only then be refused, which leaves a
    live change on record nowhere."""
    ui.seed_question("uir", "q-gone", "Raise the turn budget to 600?",
                     extra={"config_patch": {"budgets": {"max_turns": 600}}})
    ui_page.goto(f"{ui.url}/#/questions")
    expect(ui_page.get_by_role("button", name="approve & apply")).to_have_count(1)

    _withdraw(ui_page, "q-gone")
    ui_page.goto(f"{ui.url}/#/questions?view=answered")
    settled = answered_row(ui_page)
    expect(settled).to_contain_text("Raise the turn budget to 600?")
    expect(settled.locator("[data-config-proposal]")).to_have_count(0)
    expect(settled.get_by_role("button", name="approve & apply")).to_have_count(0)


def test_answering_a_card_withdrawn_meanwhile_takes_the_card_away(ui, ui_page):
    """While an answer is typed the page holds its repaint back, so the withdrawn card is still on
    screen. The refused answer must not leave its buttons standing for another try."""
    ui.seed_question("uir", "q-gone", "Should we rebuild the exporter?")
    ui_page.goto(f"{ui.url}/#/questions")
    box = ui_page.locator('textarea[data-persist="answer-q-gone"]')
    box.fill("yes, rebuild it")
    with ui_page.expect_response(lambda r: "/api/questions" in r.url
                                 and r.request.method == "GET"):
        _withdraw(ui_page, "q-gone")
    round_trip(ui_page)
    expect(box).to_have_value("yes, rebuild it")        # nobody took it from under the typing

    box.press("Enter")
    expect(visible_toast(ui_page)).to_contain_text("was withdrawn")
    expect(ui_page.locator(".question-item")).to_have_count(0)
    expect(ui_page.locator(".q-count")).to_have_text("Nothing waits on you.")
