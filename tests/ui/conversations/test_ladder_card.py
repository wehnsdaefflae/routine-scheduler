"""Oversight of a conversation, set from its own page: the switch and the rung height are its
config, the turn interval its tuning, and the panel speaks of replies and not of a routine's runs.
"""

import yaml
from playwright.sync_api import expect

from conversation_page import open_settings
from ui_helpers import start_conversation, visible_toast


def test_a_conversation_is_switched_into_oversight_from_its_own_page(ui, ui_page):
    """The switch reaches THIS conversation's routine.yaml, which each reply starts from."""
    _slug, conv = start_conversation(ui, ui_page, "review the migration plan")
    open_settings(ui_page, "[data-ladder-enabled]")

    switch = ui_page.locator("[data-ladder-enabled]")
    expect(switch).to_have_count(1)
    expect(ui_page.locator("[data-ladder-rung-height]")).to_have_count(1)
    switch.check()
    expect(visible_toast(ui_page)).to_contain_text("ladder saved")

    stored = yaml.safe_load((conv / "routine.yaml").read_text(encoding="utf-8")) or {}
    assert stored["ladder"]["enabled"] is True
    assert stored["ladder"]["rung_height"] == 3      # the default, carried by the merge


def test_the_rung_height_and_the_turn_interval_land_in_their_own_files(ui, ui_page):
    """One panel over two files: what the person decides is config, and the interval is tuning that
    a recipe revision may move."""
    _slug, conv = start_conversation(ui, ui_page, "plan the sprint")
    open_settings(ui_page, "[data-ladder-enabled]")

    # Each save is awaited by the response to its OWN request, told by the field it carries: the
    # toast of the save before is still up, and so may be that save's response.
    def commit(field, fill):
        def mine(r):
            if "/api/conversations/" not in r.url or r.request.method != "PATCH":
                return False
            try:
                return field in (r.request.post_data_json or {})
            except (ValueError, TypeError):
                return False

        with ui_page.expect_response(mine) as got:
            fill()
        assert got.value.status == 200, got.value.text()

    commit("ladder", lambda: ui_page.locator("[data-ladder-enabled]").check())
    expect(visible_toast(ui_page)).to_contain_text("ladder saved")
    height = ui_page.locator("[data-ladder-rung-height]")
    interval = ui_page.locator("[data-ladder-interval]")
    expect(interval).to_have_count(1)

    def set_height():
        height.fill("2")
        height.dispatch_event("change")

    def set_interval():
        interval.fill("20")
        interval.dispatch_event("change")

    commit("ladder", set_height)
    commit("ladder_turn_interval", set_interval)

    stored = yaml.safe_load((conv / "routine.yaml").read_text(encoding="utf-8")) or {}
    assert stored["ladder"] == {"enabled": True, "rung_height": 2}
    tuning = yaml.safe_load((conv / "tuning.yaml").read_text(encoding="utf-8")) or {}
    assert tuning["ladder_turn_interval"] == 20
    assert "ladder" not in tuning, "the config half leaked into the recipe-classed file"


def test_the_switch_says_what_it_supervises_in_a_conversation(ui, ui_page):
    """The panel is shared with the routine page, and a sentence about a routine's runs would be
    false here, whether it is on or off."""
    start_conversation(ui, ui_page, "decide the rollout order")
    open_settings(ui_page, "[data-ladder-enabled]")

    card = ui_page.locator(".ladder-set", has=ui_page.locator("[data-ladder-enabled]"))
    expect(card).to_have_count(1)
    expect(card).to_contain_text("supervise replies in this thread")
    expect(card).to_contain_text("no reply in this thread is supervised")
    expect(card).not_to_contain_text("runs of this routine")
    expect(card).not_to_contain_text("no run of this routine")

    # and the ON state, which is a third string and the one a person sees after pressing it
    ui_page.locator("[data-ladder-enabled]").check()
    expect(card).to_contain_text("a rung reads this thread's replies")
    expect(card).not_to_contain_text("this routine's runs")


def test_the_supervisor_picker_is_on_the_model_row(ui, ui_page):
    """The overseer's model is a role that falls back to the conversation's own main model. A role
    the header does not send is dropped by its next save, so it needs its picker."""
    start_conversation(ui, ui_page, "write the release note")
    row = ui_page.locator(".conv-model")
    expect(row).to_have_count(1)
    expect(row).to_contain_text("supervisor")
    picker = row.locator('select[title*="supervisor"]')
    expect(picker).to_have_count(1)
    expect(picker.locator("option").first).to_contain_text("this thread's main model")
