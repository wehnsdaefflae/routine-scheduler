"""Side table-of-contents (toc.js): the page's h2 sections listed in the navigation rail, with
click-to-jump; hidden where the rail has no room for words.
"""

from playwright.sync_api import expect


def test_toc_lists_sections_and_jumps(ui, ui_page):
    ui_page.set_viewport_size({"width": 1425, "height": 900})
    ui_page.goto(f"{ui.url}/#/settings")
    ui_page.wait_for_selector("#sec-connections")
    toc = ui_page.locator(".side-toc")
    expect(toc).to_be_visible()
    # it is IN the rail, not a second fixed block in a margin that may not exist
    assert toc.evaluate("e => e.closest('.topbar') !== null"), "the index is not in the rail"
    expect(toc.locator(".toc-link", has_text="Connections")).to_be_visible()
    expect(toc.locator(".toc-link", has_text="Secrets")).to_be_visible()
    # clicking a TOC entry scrolls its section into view
    toc.locator(".toc-link", has_text="Notifications").click()
    expect(ui_page.locator("#sec-notifications")).to_be_in_viewport()


def test_toc_hidden_on_the_icon_rail(ui, ui_page):
    """At 1000px the rail drops its labels for a 68px icon strip — there is nowhere to read a
    section name, so the index hides and the page is read top-to-bottom."""
    ui_page.set_viewport_size({"width": 1000, "height": 900})
    ui_page.goto(f"{ui.url}/#/settings")
    ui_page.wait_for_selector("#sec-connections")
    expect(ui_page.locator(".side-toc")).to_be_hidden()


def test_the_rail_holds_destinations_and_nothing_else(ui, ui_page):
    """The clock and the theme control left the rail: the version and the timezone are the
    daemon lamp's tooltip, the theme is a Settings choice. The foot that held them takes no
    room, so the destinations are the rail's whole content."""
    ui_page.set_viewport_size({"width": 1425, "height": 900})
    ui_page.goto(f"{ui.url}/#/help")
    ui_page.wait_for_selector("#nav a")
    expect(ui_page.locator(".topbar .rail-foot")).to_be_hidden()
    expect(ui_page.locator(".topbar .theme-toggle")).to_have_count(0)


def test_toc_links_and_settings_chips_are_reached_from_the_keyboard(ui, ui_page):
    """Both were elements with a click handler and nothing else — a TOC link is an <a> with no
    href (a hash would hand the destination to the router), a Settings chip a <span> — so Tab
    passed them by and Enter did nothing. They are tab stops now, pressed with Enter or Space."""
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
