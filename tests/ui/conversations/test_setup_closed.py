"""A new conversation's settings are a detour from its one action, so the panel starts closed at
every width."""

from playwright.sync_api import expect


def test_the_pre_start_settings_start_closed_and_remember_being_opened(ui, ui_page):
    """Opened once, it is open on the next visit in this browser."""
    ui_page.set_viewport_size({"width": 1400, "height": 900})
    ui_page.goto(f"{ui.url}/#/conversations")
    setup = ui_page.locator(".conv-setup")
    expect(setup).to_have_count(1)
    expect(setup).not_to_have_attribute("open", "")
    setup.locator("summary").first.click()
    expect(setup).to_have_attribute("open", "")
    ui_page.reload()
    expect(ui_page.locator(".conv-setup")).to_have_attribute("open", "")
