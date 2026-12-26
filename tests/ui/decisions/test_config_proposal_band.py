"""The band that carries a proposed config change on a decision card
(components/decisions/config-proposal.js): drawn by the renderer, while the PATCH, the check of what
was really applied and the lock against a second click stay the host's."""

from __future__ import annotations

import json
import re

from playwright.sync_api import expect

from rsched.core.paths import atomic_write_json
from ui_helpers import held_requests, stored_config, until, visible_toast

QID = "q-20261202-100000-1"
PATCH_UIR = re.compile(r"/api/routines/uir$")


def _proposal(ui, page, turns: int):
    """An open card proposing `turns` for the routine that asks; returns the card and its band."""
    ui.seed_question("uir", QID, f"Raise the turn budget to {turns}?",
                     extra={"config_patch": {"budgets": {"max_turns": turns}}})
    page.goto(f"{ui.url}/#/questions")
    card = page.locator(".question-item", has_text=f"Raise the turn budget to {turns}").first
    expect(card).to_be_visible()
    return card, card.locator(f'[data-config-proposal="{QID}"]')


def _turns(ui) -> int | None:
    return stored_config(ui).get("budgets", {}).get("max_turns")


def test_the_band_is_a_drawn_surface_that_shows_the_whole_patch(ui, ui_page):
    """A config change is read as a whole before it is approved, so the patch text stands in the
    band, as the direct child the phone layout gives the full width to, above ONE apply control."""
    card, band = _proposal(ui, ui_page, 91)
    expect(band).to_have_count(1)
    note = band.locator(".a2-surface .flow-note")
    expect(note).to_have_count(1)
    expect(note.locator("> pre.doc")).to_have_count(1)
    expect(note).to_contain_text("a run can't edit routine.yaml")
    expect(note).to_contain_text("max_turns")
    apply_btn = band.locator("button.a2-node")
    expect(apply_btn).to_have_count(1)
    expect(apply_btn).to_have_text("approve & apply")
    expect(card.locator(".a2-error")).to_have_count(0)


def test_applying_patches_the_routine_that_asked(ui, ui_page):
    """A record that names no target is about its asker: the click sends exactly the proposed keys
    to that routine and they land in its routine.yaml. The FILE is asserted, because the store
    repaints the card from the server a moment later."""
    card, _band = _proposal(ui, ui_page, 92)
    with ui_page.expect_request(
            lambda r: r.method == "PATCH" and PATCH_UIR.search(r.url)) as sent:
        card.get_by_role("button", name="approve & apply").click()
    assert sent.value.post_data_json == {"budgets": {"max_turns": 92}}, sent.value.post_data_json
    until(lambda: _turns(ui) == 92, what="the routine patch")
    expect(card).to_contain_text("approved & applied the proposed config change")


def test_a_key_the_endpoint_dropped_is_never_reported_as_applied(ui, ui_page):
    """An endpoint answers 200 and leaves out a field it does not support, so the band checks every
    key it sent against the `updated` list: a false receipt would tell the asking run that the
    change is live."""
    card, band = _proposal(ui, ui_page, 93)
    ui_page.route(PATCH_UIR, lambda route: route.fulfill(
        status=200, content_type="application/json",
        body=json.dumps({"ok": True, "updated": []})))
    card.get_by_role("button", name="approve & apply").click()
    expect(visible_toast(ui_page)).to_contain_text("not applicable to a routine")
    expect(card).not_to_contain_text("the config change was applied")
    expect(band.locator(".a2-surface")).to_have_count(1)
    expect(band.get_by_role("button", name="approve & apply")).to_be_enabled()


def test_the_apply_control_is_dead_while_its_patch_is_out(ui, ui_page):
    """A drawn button is a new element after every repaint, so a lock held on the element would be
    lost to the first one and a second click would send a second PATCH."""
    card, _band = _proposal(ui, ui_page, 94)
    with held_requests(ui_page, PATCH_UIR) as held:
        card.get_by_role("button", name="approve & apply").click()
        until(lambda: held, what="the config PATCH", page=ui_page)
        expect(card.get_by_role("button", name="approve & apply")).to_be_disabled()
    until(lambda: _turns(ui) == 94, what="the patch applied after the lock")


def test_a_proposal_whose_asker_has_no_config_draws_read_only(ui, ui_page):
    """A detached task has no config to patch, so the band says so and draws no control: a button
    there could only fail."""
    atomic_write_json(ui.routine_dir("uir") / "questions" / "pending" / f"{QID}.json", {
        "qid": QID, "question": "Raise the budget for this one-shot task?",
        "mode": "deferred", "type": "text", "options": [], "default": "",
        "asked": "20261202-100000", "background": True,
        "config_patch": {"budgets": {"max_turns": 95}}})
    ui_page.goto(f"{ui.url}/#/questions")
    band = ui_page.locator(".question-item", has_text="one-shot task").locator(
        f'[data-config-proposal="{QID}"]')
    expect(band.locator(".a2-surface")).to_have_count(1)
    expect(band).to_contain_text("has no config to patch")
    expect(band.locator("button")).to_have_count(0)
    expect(band.locator(".a2-error")).to_have_count(0)
