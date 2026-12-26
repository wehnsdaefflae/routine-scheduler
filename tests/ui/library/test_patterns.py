"""The Library's settings patterns: every pattern, what it carries in words, who follows it —
and the one lever the Library owns over them, delete.
"""

from __future__ import annotations

from playwright.sync_api import expect

from ui_helpers import configure, stored_config, until


def test_the_library_lists_every_pattern_readably(ui, ui_page):
    configure(ui, pattern="watcher")
    ui_page.goto(f"{ui.url}/#/library")
    section = ui_page.locator("[data-patterns]")
    expect(section).to_be_visible()
    watcher = section.locator('.pat[data-pattern="watcher"]')
    expect(watcher.locator(".pat-title")).to_have_text("Watcher")
    expect(watcher.locator(".pat-meta")).to_contain_text("1 routine")
    expect(ui_page.locator('[data-count="patterns"]')).to_contain_text("patterns")

    watcher.locator(".pat-head").click()
    body = watcher.locator(".pat-body")
    expect(body).to_be_visible()
    # the settings read as words, never as the pattern's JSON
    schedule = body.locator('tr[data-setting="schedule"]')
    expect(schedule).to_contain_text("Schedule")
    assert "{" not in schedule.inner_text()
    expect(body.locator('tr[data-setting="budgets"]')).to_contain_text("turns")
    expect(body.locator(".pat-foot a")).to_have_attribute("href", "#/routine/uir")
    # a pattern is made on a routine page, so the Library offers no editor for one
    expect(section.locator("textarea, input[type=text]")).to_have_count(0)


def test_deleting_a_pattern_leaves_its_followers_values_alone(ui, ui_page):
    configure(ui, pattern="watcher")
    before = {k: v for k, v in stored_config(ui).items() if k != "pattern"}
    pattern_file = ui.server_cfg.libraries_home / "patterns" / "watcher.yaml"
    assert pattern_file.exists()

    ui_page.goto(f"{ui.url}/#/library/pattern/watcher")
    row = ui_page.locator('.pat[data-pattern="watcher"]')
    expect(row.locator(".pat-body")).to_be_visible()             # the deep link unfolds it
    row.locator("[data-delete-pattern]").click()
    dialog = ui_page.locator(".modal-overlay")
    expect(dialog).to_contain_text(
        "keep every value they hold and simply follow no pattern afterwards")
    expect(dialog).to_contain_text("uir")
    dialog.get_by_role("button", name="delete", exact=True).click()

    expect(ui_page.locator("#toast:not([hidden])")).to_contain_text("follow no pattern now")
    until(lambda: not pattern_file.exists(), what="the pattern file to go")
    after = stored_config(ui)
    assert "pattern" not in after
    assert {k: v for k, v in after.items() if k != "pattern"} == before
    expect(ui_page.locator('.pat[data-pattern="watcher"]')).to_have_count(0)


def test_a_patterns_address_shows_it_on_a_phone(ui, ui_page):
    """A document's address hides the catalogue on a phone, because its editor is drawn below. A
    pattern has no editor: it unfolds in its own row, which must therefore stay."""
    ui_page.set_viewport_size({"width": 390, "height": 844})
    ui_page.goto(f"{ui.url}/#/library/pattern/watcher")
    expect(ui_page.locator('.pat[data-pattern="watcher"] .pat-body')).to_be_visible()
