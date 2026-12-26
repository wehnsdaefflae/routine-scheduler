"""An answer is sent once, however it is started (components/decisions/answer-form.js)."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from ui_helpers import hold_requests, release, until

ANSWER = re.compile(r"/api/questions/q-color/answer$")


def test_a_double_clicked_option_sends_one_answer(ui, ui_page):
    ui.seed_question("uir", "q-color", "Which color should the report use?",
                     options=["red", "blue"])
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item")
    expect(card).to_be_visible()
    held = hold_requests(ui_page, ANSWER)

    card.get_by_role("button", name="1 · red").dblclick()
    until(lambda: held, what="the answer POST", page=ui_page)
    ui_page.wait_for_timeout(400)
    assert len(held) == 1, f"{len(held)} answer POSTs for one decision"
    expect(card.get_by_role("button", name="2 · blue")).to_be_disabled()   # all of it waits

    release(ui_page, ANSWER, held)
    expect(card).to_contain_text("answered")


def test_enter_pressed_twice_sends_one_answer(ui, ui_page):
    ui.seed_question("uir", "q-color", "Which color should the report use?")
    ui_page.goto(f"{ui.url}/#/questions")
    box = ui_page.locator('textarea[data-persist="answer-q-color"]')
    expect(box).to_be_visible()
    held = hold_requests(ui_page, ANSWER)

    box.fill("teal")
    box.press("Enter")
    box.press("Enter")
    until(lambda: held, what="the answer POST", page=ui_page)
    ui_page.wait_for_timeout(400)
    assert len(held) == 1, f"{len(held)} answer POSTs for one answer"
    release(ui_page, ANSWER, held)


def test_the_arrow_keys_visit_every_open_card_after_one_was_answered(ui, ui_page):
    """An answered box leaves the ↑/↓ order, which shifts the ones after it: the next press must
    reach the very next card, not skip one."""
    for i in range(1, 5):
        ui.seed_question("uir", f"q-{i}", f"Question number {i}?",
                         extra={"asked": f"2026070{i}-080000"})
    ui_page.goto(f"{ui.url}/#/questions")

    def box(i):
        return ui_page.locator(f'textarea[data-persist="answer-q-{i}"]')

    expect(box(1)).to_be_focused()
    box(1).fill("one")
    box(1).press("Enter")
    expect(box(2)).to_be_focused()
    box(2).press("ArrowDown")
    expect(box(3)).to_be_focused()
    box(3).press("ArrowUp")
    expect(box(2)).to_be_focused()


def test_the_arrow_keys_pass_over_a_declined_card(ui, ui_page):
    """A decline takes the box off the page; left in the order it swallowed one press."""
    for i in range(1, 5):
        ui.seed_question("uir", f"q-{i}", f"Question number {i}?",
                         extra={"asked": f"2026070{i}-080000"})
    ui_page.goto(f"{ui.url}/#/questions")

    def box(i):
        return ui_page.locator(f'textarea[data-persist="answer-q-{i}"]')

    expect(box(1)).to_be_focused()
    # the next list repaints the cards and starts a fresh order: this is about the time before it
    ui_page.route(re.compile(r"/api/questions(\?|$)"), lambda route: route.abort())
    ui_page.locator(".question-item", has_text="Question number 2?").locator(
        "[data-decline]").click()
    expect(box(2)).to_have_count(0)
    box(1).focus()
    box(1).press("ArrowDown")
    expect(box(3)).to_be_focused()
    box(3).press("ArrowUp")
    expect(box(1)).to_be_focused()
    box(1).fill("one")
    box(1).press("Enter")
    expect(box(3)).to_be_focused()


def test_a_repaint_during_an_answer_does_not_send_the_focus_to_the_top(ui, ui_page):
    """A new list painted while an answer is in flight replaces its box. The focus still goes on to
    the card after the answered one, not back to the first."""
    for i in range(1, 5):
        ui.seed_question("uir", f"q-{i}", f"Question number {i}?", options=["yes", "no"],
                         extra={"asked": f"2026070{i}-080000"})
    ui_page.goto(f"{ui.url}/#/questions")
    cards = ui_page.locator(".question-item")
    expect(cards).to_have_count(4)
    pattern = re.compile(r"/api/questions/q-2/answer$")
    held = hold_requests(ui_page, pattern)
    cards.nth(1).get_by_role("button", name="1 · yes").click()
    until(lambda: held, what="the answer POST", page=ui_page)

    ui.seed_question("uir", "q-5", "Question number 5?", extra={"asked": "20260705-080000"})
    ui_page.evaluate("""() => window.dispatchEvent(new CustomEvent("rsched-bus",
        { detail: { event: "run_started" } }))""")
    expect(cards).to_have_count(5)
    release(ui_page, pattern, held)
    expect(ui_page.locator('textarea[data-persist="answer-q-3"]')).to_be_focused()
