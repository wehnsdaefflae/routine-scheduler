"""An answer is sent once, however it is started, and the keyboard then goes on to the next card
that still asks (components/decisions/answer-form.js, views/decisions/answer-order.js)."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from rsched.core.paths import atomic_write_json
from ui_helpers import bus_event, held_requests, round_trip, until

ANSWER = re.compile(r"/api/questions/q-color/answer$")
LIST = re.compile(r"/api/questions(\?|$)")


def _click_twice(card):
    card.get_by_role("button", name="1 · red").dblclick()


def _enter_twice(card):
    box = card.locator('textarea[data-persist="answer-q-color"]')
    box.fill("teal")
    box.press("Enter")
    box.press("Enter")


@pytest.mark.parametrize("answer", [_click_twice, _enter_twice])
def test_an_answer_started_twice_is_sent_once(ui, ui_page, answer):
    """While one answer is out every control that could send another is dead: the second would be
    refused as a duplicate, or overwrite the first."""
    ui.seed_question("uir", "q-color", "Which color should the report use?",
                     options=["red", "blue"])
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item")
    expect(card).to_be_visible()
    with held_requests(ui_page, ANSWER) as held:
        answer(card)
        until(lambda: held, what="the answer POST", page=ui_page)
        round_trip(ui_page)
        assert len(held) == 1, f"{len(held)} answer POSTs for one decision"
        expect(card.get_by_role("button", name="2 · blue")).to_be_disabled()
    expect(card).to_contain_text("answered")


def _four_cards(ui, **second):
    """Four open cards in reading order; `second` is merged into the second one's record."""
    for i in range(1, 5):
        ui.seed_question("uir", f"q-{i}", f"Question number {i}?",
                         extra={"asked": f"2026070{i}-080000", "class": "blocking",
                                **(second if i == 2 else {})})


def _box(page, i):
    return page.locator(f'textarea[data-persist="answer-q-{i}"]')


def test_the_arrow_keys_visit_every_open_card_after_one_was_answered(ui, ui_page):
    """An answered box leaves the order and shifts the ones after it: the next press must reach the
    very next card, not skip one."""
    _four_cards(ui)
    ui_page.goto(f"{ui.url}/#/questions")

    expect(_box(ui_page, 1)).to_be_focused()
    _box(ui_page, 1).fill("one")
    _box(ui_page, 1).press("Enter")
    expect(_box(ui_page, 2)).to_be_focused()
    _box(ui_page, 2).press("ArrowDown")
    expect(_box(ui_page, 3)).to_be_focused()
    _box(ui_page, 3).press("ArrowUp")
    expect(_box(ui_page, 2)).to_be_focused()


#: How a card is settled without its answer box: the control pressed, and the record it needs.
SETTLED_OTHERWISE = {
    "decline": ("decline", {}),
    "defer": ("defer to next run", {"mode": "blocking"}),
    "apply": ("approve & apply", {"config_patch": {"budgets": {"max_turns": 91}}}),
}


@pytest.mark.parametrize("how", SETTLED_OTHERWISE)
def test_the_arrow_keys_pass_over_a_card_settled_without_an_answer(ui, ui_page, how):
    """Declining, deferring or applying a card takes its box off the page while the order still
    holds it: left there, the box swallows one key press and the reader is stuck."""
    button, record = SETTLED_OTHERWISE[how]
    _four_cards(ui, **record)
    if how == "defer":      # only a parked run's question can be deferred
        run = ui.seed_run("uir", "20260702-080000", "waiting_user")
        atomic_write_json(run / "status.json", {
            "run_id": "uir:20260702-080000", "state": "waiting_user", "turn": 1,
            "question": {"qid": "q-2", "mode": "blocking", "question": "Question number 2?"}})
    ui_page.goto(f"{ui.url}/#/questions")
    expect(_box(ui_page, 1)).to_be_focused()
    # the next list repaints the cards and starts a fresh order: this is about the time before it
    ui_page.route(LIST, lambda route: route.abort())
    ui_page.locator(".question-item", has_text="Question number 2?").get_by_role(
        "button", name=button, exact=True).click()
    expect(_box(ui_page, 2)).to_have_count(0)

    _box(ui_page, 1).focus()
    _box(ui_page, 1).press("ArrowDown")
    expect(_box(ui_page, 3)).to_be_focused()
    _box(ui_page, 3).press("ArrowUp")
    expect(_box(ui_page, 1)).to_be_focused()
    _box(ui_page, 1).fill("one")
    _box(ui_page, 1).press("Enter")
    expect(_box(ui_page, 3)).to_be_focused()


def test_a_repaint_during_an_answer_does_not_send_the_focus_to_the_top(ui, ui_page):
    """A new list painted while an answer is in flight replaces its box. The focus still goes on to
    the card after the answered one, not back to the first."""
    for i in range(1, 5):
        ui.seed_question("uir", f"q-{i}", f"Question number {i}?", options=["yes", "no"],
                         extra={"asked": f"2026070{i}-080000"})
    ui_page.goto(f"{ui.url}/#/questions")
    cards = ui_page.locator(".question-item")
    expect(cards).to_have_count(4)
    with held_requests(ui_page, re.compile(r"/api/questions/q-2/answer$")) as held:
        cards.nth(1).get_by_role("button", name="1 · yes").click()
        until(lambda: held, what="the answer POST", page=ui_page)
        ui.seed_question("uir", "q-5", "Question number 5?", extra={"asked": "20260705-080000"})
        bus_event(ui_page, "run_started")
        expect(cards).to_have_count(5)
    expect(_box(ui_page, 3)).to_be_focused()
