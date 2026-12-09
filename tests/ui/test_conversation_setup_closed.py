"""A new conversation's pre-start settings are a detour, not the page: the panel starts closed at every width — the operator starts conversations on the defaults and never opened it — and opening it once is remembered per browser."""

from playwright.sync_api import expect


def test_the_pre_start_settings_start_closed_and_remember_being_opened(ui, ui_page):
    """A new conversation's one action is at the top; the settings are a detour that starts
    closed at desktop width too, and opening it once keeps it open on the next visit."""
    ui_page.set_viewport_size({"width": 1400, "height": 900})
    ui_page.goto(f"{ui.url}/#/conversations")
    setup = ui_page.locator(".conv-setup")
    expect(setup).to_have_count(1)
    expect(setup).not_to_have_attribute("open", "")
    setup.locator("summary").first.click()
    expect(setup).to_have_attribute("open", "")
    ui_page.reload()
    expect(ui_page.locator(".conv-setup")).to_have_attribute("open", "")
