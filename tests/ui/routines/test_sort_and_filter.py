"""The Routines table's own two controls: the sortable headers and the state filter."""

from __future__ import annotations

from playwright.sync_api import expect

from ui_helpers import open_menu


def _seed_last_run(ui):
    """A finished run, so the fixture routine has a last-run state to filter on."""
    ui.seed_run("uir", "20260714-070000", "finished", summary="done")


def _names(ui_page):
    return ui_page.locator("table.list tbody tr td:first-child a").all_text_contents()


def test_the_active_column_reverses_on_a_second_click(ui, ui_page, make_routine):
    """A header sorts by its column and reverses it on the next click, with an arrow that says which."""
    make_routine(slug="zzz")
    _seed_last_run(ui)
    ui_page.goto(f"{ui.url}/#/routines")
    ui_page.wait_for_selector("table.list")

    head = ui_page.locator("table.list th", has_text="routine")
    head.click()
    expect(head).to_contain_text("▴")        # a new column starts at its natural direction
    first = _names(ui_page)

    head.click()
    expect(head).to_contain_text("▾")        # the same column flips instead of no-opping
    assert _names(ui_page) == list(reversed(first))

    head.click()
    expect(head).to_contain_text("▴")        # and back again
    assert _names(ui_page) == first


def test_the_sort_choice_survives_a_reload(ui, ui_page, make_routine):
    """It is stored per browser: an operator who sorts by name means it next time too."""
    make_routine(slug="zzz")
    _seed_last_run(ui)
    ui_page.goto(f"{ui.url}/#/routines")
    ui_page.wait_for_selector("table.list")
    ui_page.locator("table.list th", has_text="routine").click()
    expect(ui_page.locator("table.list th", has_text="routine")).to_contain_text("▴")

    ui_page.reload()
    ui_page.wait_for_selector("table.list")
    expect(ui_page.locator("table.list th", has_text="routine")).to_contain_text("▴")


def test_a_state_chip_filters_the_table(ui, ui_page):
    """The chips are a filter, not a sort: picking one that nothing matches empties the table
    and says so, rather than silently showing everything."""
    _seed_last_run(ui)
    ui_page.goto(f"{ui.url}/#/routines")
    ui_page.wait_for_selector("table.list")
    assert _names(ui_page)

    open_menu(ui_page)   # the chips ride the page's ⋯ menu
    ui_page.locator(".filterbar .tag", has_text="failed").click()
    expect(ui_page.locator(".empty")).to_be_visible()

    ui_page.locator(".filterbar .tag", has_text="failed").click()   # off again
    expect(ui_page.locator("table.list")).to_be_visible()
