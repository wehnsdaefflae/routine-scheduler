"""A form whose host lends it no extra controls draws no error where they would go: four of the
five hosts that build this form pass none, so no slot is registered for them, and a surface that
NAMES an unregistered slot is a composition defect the renderer is right to report in place —
which is why declaring the slot unconditionally put a red `HostSlot: no host node for slot
"null"` box under the answer button on every one of those surfaces. These are browser tests on
the surface itself, because the box is a rendered node and a unit assertion on the composed
envelope would pass just as happily with the renderer drawing an error underneath it."""

from __future__ import annotations

from playwright.sync_api import expect


def test_the_run_views_question_panel_draws_no_missing_slot_error(ui, ui_page):
    """The panel lends the form no extra controls, so nothing may be drawn where they would go,
    and the rest of the form must still be there — which is what separates this from a fix that
    simply drops the answer row."""
    ui.seed_run("uir", "20260715-100000", "waiting_user",
                question={"qid": "q-xs", "question": "Which path?", "options": ["a", "b"],
                          "default": "a", "asked": "20260715-100000"})
    ui.seed_question("uir", "q-xs", "Which path?", mode="blocking", default="a")
    ui_page.goto(f"{ui.url}/#/run/uir:20260715-100000")
    box = ui_page.locator(".panel.warn", has_text="Which path?")
    expect(box).to_be_visible()
    form = box.locator('[data-answer-form="q-xs"]')
    expect(form).to_have_count(1)
    expect(form.locator("textarea")).to_have_count(1)
    expect(form.get_by_role("button", name="answer", exact=True)).to_be_visible()
    expect(form.locator(".a2-error")).to_have_count(0)
    assert "no host node for slot" not in (box.inner_text() or "")


def test_the_decisions_card_still_mounts_the_extra_controls_it_does_lend(ui, ui_page):
    """The one host that DOES lend its own controls must still mount them inside the answer row,
    so the fix cannot be "stop drawing extras": a card whose lifecycle controls fell outside the
    surface would be the same defect wearing a different face."""
    ui.seed_question("uir", "q-xe", "Which way?", options=["one", "two"])
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item")
    expect(card).to_be_visible()
    form = card.locator('[data-answer-form="q-xe"]')
    expect(form).to_have_count(1)
    expect(form.locator(".a2-error")).to_have_count(0)
    expect(form.locator("input, textarea")).not_to_have_count(0)
