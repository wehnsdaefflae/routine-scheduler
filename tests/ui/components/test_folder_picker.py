"""The folder picker: what the reader types stands until they send it, and the field says where they
are when the picker went there itself."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from ui_helpers import open_conversation_setup, picker_ready, until

LISTING = re.compile(r"/api/fs/list")


def test_the_opening_listing_does_not_overwrite_a_typed_path(ui, ui_page):
    """The field takes typing at once, while the first listing is still on its way. That listing may
    draw its own folder and must not touch the field: "go" reads it, and would open the wrong
    one."""
    (ui.tmp / "few" / "inner").mkdir(parents=True)
    typed = str(ui.tmp / "few")
    open_conversation_setup(ui, ui_page)
    held: list = []

    def hold_the_first(route):       # never unrouted: that would release it on the spot
        if held:
            route.continue_()
        else:
            held.append(route)

    ui_page.route(LISTING, hold_the_first)
    ui_page.get_by_role("button", name="+ add directory…").first.click()
    dlg = ui_page.get_by_role("dialog", name=re.compile("folder"))
    field = dlg.locator("input.code")
    try:
        expect(field).to_be_focused()
        until(lambda: held, what="the opening listing to be asked for", page=ui_page)
        field.fill(typed)
    finally:
        for route in held:
            route.continue_()
    expect(dlg.locator(".dirpicker-list .dp-row").first).to_be_visible()     # it has landed
    expect(field).to_have_value(typed)

    dlg.get_by_role("button", name="go", exact=True).click()
    expect(dlg.get_by_role("button", name=re.compile("inner"))).to_be_visible()
    expect(field).to_have_value(re.compile(r"/few$"))     # resolved, perhaps through a symlink


def test_the_picker_still_fills_the_field_when_it_navigates_itself(ui, ui_page):
    """A click on a folder has to show where the reader now is."""
    (ui.tmp / "outer" / "inner").mkdir(parents=True)

    open_conversation_setup(ui, ui_page)
    ui_page.get_by_role("button", name="+ add directory…").first.click()
    dlg = ui_page.get_by_role("dialog", name=re.compile("folder"))
    picker_ready(dlg)
    dlg.locator("input.code").fill(str(ui.tmp / "outer"))
    ui_page.keyboard.press("Enter")
    expect(dlg.locator("input.code")).to_have_value(re.compile(r"/outer$"))

    dlg.get_by_role("button", name=re.compile("inner")).click()
    expect(dlg.locator("input.code")).to_have_value(re.compile(r"/outer/inner$"))


def test_no_folder_can_be_selected_before_one_is_shown(ui, ui_page):
    """With nothing listed there is no folder to answer, and an empty answer would be stored as a
    root without a path."""
    grantable = ui.tmp / "grantable"
    grantable.mkdir()
    open_conversation_setup(ui, ui_page)
    ui_page.route(LISTING, lambda r: r.fulfill(status=500, json={"detail": "no listing"}))
    ui_page.get_by_role("button", name="+ add directory…").first.click()
    dialog = ui_page.get_by_role("dialog", name=re.compile("folder"))
    select = dialog.get_by_role("button", name="select this folder")
    expect(dialog).to_contain_text("no listing")
    expect(select).to_be_disabled()
    ui_page.unroute(LISTING)
    # A folder holding no credential store: the daemon's own home, which the picker opens at,
    # contains the instance config dir and is ungrantable on purpose — a listing landing is
    # what re-enables the button, not any listing at all.
    dialog.locator("input.code").fill(str(grantable))
    dialog.get_by_role("button", name="go", exact=True).click()
    expect(select).to_be_enabled()
