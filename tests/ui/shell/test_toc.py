"""The index of a page's sections stands in the navigation rail and jumps to each of them, by mouse
and by keyboard; where the rail has no room for words it is not there."""

from playwright.sync_api import expect


def test_the_index_lists_the_sections_and_jumps(ui, ui_page):
    """It is IN the rail, the one place every page keeps free. A rail narrowed to icons has nowhere
    to read a section's name, so the index goes."""
    ui_page.set_viewport_size({"width": 1425, "height": 900})
    ui_page.goto(f"{ui.url}/#/settings")
    ui_page.wait_for_selector("#sec-connections")
    toc = ui_page.locator(".side-toc")
    expect(toc).to_be_visible()
    assert toc.evaluate("e => e.closest('.topbar') !== null"), "the index is not in the rail"
    expect(toc.locator(".toc-link", has_text="Connections")).to_be_visible()
    expect(toc.locator(".toc-link", has_text="Secrets")).to_be_visible()
    toc.locator(".toc-link", has_text="Notifications").click()
    expect(ui_page.locator("#sec-notifications")).to_be_in_viewport()
    ui_page.set_viewport_size({"width": 1000, "height": 900})
    expect(toc).to_be_hidden()


def test_index_links_and_settings_chips_work_from_the_keyboard(ui, ui_page):
    """Neither is a link the browser knows: an address in the hash would go to the router. So each is
    made a tab stop that Enter or Space presses."""
    ui_page.set_viewport_size({"width": 1425, "height": 900})
    ui_page.goto(f"{ui.url}/#/settings")
    ui_page.wait_for_selector("#sec-connections")
    link = ui_page.locator(".side-toc .toc-link", has_text="Notifications")
    assert link.get_attribute("tabindex") == "0"
    link.focus()
    ui_page.keyboard.press("Enter")
    expect(ui_page.locator("#sec-notifications")).to_be_in_viewport()

    chip = ui_page.locator(".settings-nav .tag.click", has_text="Secrets")
    assert chip.get_attribute("tabindex") == "0" and chip.get_attribute("role") == "button"
    chip.focus()
    ui_page.keyboard.press(" ")
    expect(ui_page.locator("#sec-secrets")).to_be_in_viewport()
    expect(chip).to_have_class("tag click on")
