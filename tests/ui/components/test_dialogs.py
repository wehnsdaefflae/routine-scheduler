"""The console's modals are keyboard dialogs (components/ui/dialog.js and its users)."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from artifacts_on_page import open_run, seed_artifacts
from ui_helpers import open_conversation_setup, open_menu, picker_ready, round_trip


def _open_delete_confirm(ui, ui_page):
    seed_artifacts(ui, {"notes.md": "# n"})
    open_run(ui, ui_page)
    row = ui_page.locator(".art-row")
    row.hover()
    row.locator(".art-del").click()
    dlg = ui_page.get_by_role("dialog", name=re.compile(r"Delete artifact notes\.md"))
    expect(dlg).to_be_visible()                          # it is named by its question
    return dlg, ui.routine_dir("uir") / "artifacts" / "notes.md"


def test_enter_on_the_focused_cancel_button_cancels(ui, ui_page):
    """Enter presses the button that has the focus, and is not a yes to the question."""
    dlg, kept = _open_delete_confirm(ui, ui_page)
    ui_page.keyboard.press("Shift+Tab")                  # from "delete" back to "cancel"
    expect(dlg.get_by_role("button", name="cancel")).to_be_focused()
    ui_page.keyboard.press("Enter")
    expect(ui_page.locator(".modal-overlay")).to_have_count(0)
    round_trip(ui_page)
    assert kept.exists(), "Enter on the focused cancel button deleted the file"


def test_the_keyboard_stays_in_a_dialog_after_a_click_on_its_text(ui, ui_page):
    """Such a click takes the focus off the buttons. Backwards from the message, the first thing in
    the dialog, is the page behind it, and Escape must still cancel."""
    dlg, kept = _open_delete_confirm(ui, ui_page)
    dlg.locator(".dlg-msg").click()
    ui_page.keyboard.press("Shift+Tab")
    assert ui_page.evaluate("() => !!document.activeElement.closest('.modal-overlay')")
    dlg.locator(".dlg-msg").click()
    ui_page.keyboard.press("Escape")
    expect(ui_page.locator(".modal-overlay")).to_have_count(0)
    round_trip(ui_page)
    assert kept.exists()


def test_the_folder_picker_is_a_keyboard_dialog(ui, ui_page):
    """Typing a path is the way in, and closing it leaves the reader where they were."""
    open_conversation_setup(ui, ui_page)
    add = ui_page.get_by_role("button", name="+ add directory…").first
    add.click()
    dlg = ui_page.get_by_role("dialog", name=re.compile("folder"))
    expect(dlg).to_be_visible()
    expect(dlg.locator("input.code")).to_be_focused()
    ui_page.keyboard.press("Escape")
    expect(ui_page.locator(".modal-overlay")).to_have_count(0)
    expect(add).to_be_focused()


def test_a_folder_row_is_reached_and_opened_by_keyboard(ui, ui_page):
    """Every row is a button, so a folder can be opened without a mouse, and the field follows."""
    (ui.tmp / "pick" / "inner").mkdir(parents=True)
    open_conversation_setup(ui, ui_page)
    ui_page.get_by_role("button", name="+ add directory…").first.click()
    dlg = ui_page.get_by_role("dialog", name=re.compile("folder"))
    picker_ready(dlg)
    dlg.locator("input.code").fill(str(ui.tmp / "pick"))
    ui_page.keyboard.press("Enter")
    folder = dlg.get_by_role("button", name=re.compile("inner"))
    expect(folder).to_be_visible()
    folder.focus()
    ui_page.keyboard.press("Enter")
    expect(dlg.locator("input.code")).to_have_value(re.compile(r"/pick/inner$"))


def test_the_lane_editor_is_a_keyboard_dialog(ui, ui_page):
    """Named, with the keyboard kept inside and given back at the end. A stray click beside it does
    not close it: that would throw a half-made lane away."""
    ui_page.goto(f"{ui.url}/#/routines")
    open_menu(ui_page)                                   # "＋ new lane" rides the ⋯ menu
    add = ui_page.get_by_role("button", name="＋ new lane")
    add.click()
    dlg = ui_page.get_by_role("dialog", name="New lane")
    expect(dlg).to_be_visible()
    for _ in range(12):                                  # Tab never leaves the editor
        ui_page.keyboard.press("Tab")
        assert ui_page.evaluate("() => !!document.activeElement.closest('[role=dialog]')")
    ui_page.mouse.click(5, 5)                            # the scrim: half-made state stays
    expect(dlg).to_be_visible()
    ui_page.keyboard.press("Escape")
    expect(ui_page.locator(".modal-overlay")).to_have_count(0)
    expect(add).to_be_focused()


def test_a_cancelled_confirm_gives_focus_back_to_the_button_that_asked(ui, ui_page):
    """The pressed button is disabled while its handler asks, and a disabled button takes no focus:
    handed back too early, it would be lost and Tab would start over at the top of the page."""
    ui_page.goto(f"{ui.url}/#/settings?section=secrets")
    ui_page.get_by_placeholder("KEY (e.g. CLAUDE_CODE_OAUTH_TOKEN)").fill("FOCUS_PROBE")
    value = ui_page.locator('textarea[placeholder="value"]')
    value.fill("x")
    value.locator("xpath=..").get_by_role("button", name="set", exact=True).click()
    delete = ui_page.locator("tr", has_text="FOCUS_PROBE").get_by_role("button", name="delete")
    delete.focus()
    ui_page.keyboard.press("Enter")
    expect(ui_page.get_by_role("dialog")).to_be_visible()
    ui_page.keyboard.press("Escape")
    expect(ui_page.get_by_role("dialog")).to_have_count(0)
    expect(delete).to_be_focused()
    expect(delete).to_be_enabled()


def test_a_toast_is_read_above_an_open_dialog(ui, ui_page):
    """A toast is often the answer to what the open dialog just did, and the scrim blurs all that
    lies under it."""
    ui_page.goto(f"{ui.url}/#/")
    ui_page.wait_for_selector("#view")
    stack = ui_page.evaluate("""() => {
        const toast = document.getElementById('toast');
        const scrim = document.createElement('div');
        scrim.className = 'modal-overlay';
        document.body.append(scrim);
        const z = (el) => Number(getComputedStyle(el).zIndex);
        const out = {toast: z(toast), scrim: z(scrim)};
        scrim.remove();
        return out;
    }""")
    assert stack["toast"] > stack["scrim"], stack
