"""What a click does, the keyboard does: a control that is no button by nature can be reached, is
pressed with Enter or Space, says its state and keeps the focus when it is drawn anew."""

from __future__ import annotations

from playwright.sync_api import expect

from rsched.core.paths import read_yaml
from rsched.fleet import lanes
from ui_helpers import configure, open_menu, start_conversation, until


def test_a_filter_chip_toggles_from_the_keyboard(ui, ui_page):
    """The whole bar is drawn anew by each press, and the keyboard stays on the chip."""
    ui_page.goto(f"{ui.url}/#/routines")
    open_menu(ui_page)
    chip = ui_page.locator(".filterbar .tag", has_text="failed")
    expect(chip).to_have_attribute("role", "button")
    expect(chip).to_have_attribute("aria-pressed", "false")

    chip.focus()
    ui_page.keyboard.press("Enter")
    expect(chip).to_have_class("tag click on")
    expect(chip).to_have_attribute("aria-pressed", "true")
    expect(chip).to_be_focused()
    expect(ui_page.locator("#view")).to_contain_text("Nothing matches this filter")
    ui_page.keyboard.press(" ")
    expect(chip).to_have_attribute("aria-pressed", "false")


def test_a_lane_row_expands_from_the_keyboard(ui, ui_page):
    """The row opens on a click anywhere in its cell; its name is the keyboard's way to the same."""
    lanes.create(ui.routines, name="Morning", on_failure="stop", members=[{"slug": "uir"}])
    ui_page.goto(f"{ui.url}/#/routines")
    toggle = ui_page.locator("tr[data-lane-row] [aria-expanded]")
    expect(toggle).to_have_attribute("aria-expanded", "false")
    expect(ui_page.locator("tr.lane-member")).to_have_count(0)

    toggle.focus()
    ui_page.keyboard.press("Enter")
    expect(ui_page.locator("tr.lane-member")).to_have_count(1)
    expect(toggle).to_have_attribute("aria-expanded", "true")
    expect(toggle).to_be_focused()
    ui_page.keyboard.press(" ")
    expect(ui_page.locator("tr.lane-member")).to_have_count(0)


def test_a_library_count_jumps_from_the_keyboard(ui, ui_page):
    """A count is the way to what it counts."""
    ui_page.goto(f"{ui.url}/#/library")
    utils = ui_page.locator('[data-count="utils"]')
    expect(utils).to_have_attribute("role", "button")
    heading = ui_page.locator("h2", has_text="Global utils")
    expect(heading).not_to_be_in_viewport()
    utils.focus()
    ui_page.keyboard.press("Enter")
    expect(heading).to_be_in_viewport()


def test_a_tag_is_removed_from_the_keyboard(ui, ui_page):
    """The cross on a tag is named after the tag it removes."""
    slug, _home = start_conversation(ui, ui_page, "Plan the trip.")

    adder = ui_page.locator(".conv-tagline input")
    adder.fill("alpha")
    adder.press("Enter")
    remove = ui_page.get_by_role("button", name="remove alpha")
    expect(remove).to_be_visible()

    remove.focus()
    ui_page.keyboard.press("Enter")
    expect(remove).to_have_count(0)
    until(lambda: not read_yaml(ui.conversations / slug / "routine.yaml").get("tags"),
          what="the tag's removal", page=ui_page)


def test_the_self_improvement_notice_is_dismissed_by_name(ui, ui_page, make_routine):
    """Its cross would be read out as "times", so it carries a name."""
    make_routine(slug="self-audit")
    configure(ui, "self-audit", tags=["meta"], enabled=False)
    ui_page.goto(f"{ui.url}/#/help")
    banner = ui_page.locator("#meta-banner")
    expect(banner).to_contain_text("Self-improvement is off")
    banner.get_by_role("button", name="dismiss").click()
    expect(banner).to_be_hidden()
