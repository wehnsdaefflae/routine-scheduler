"""The weekly schedule's day set."""

from __future__ import annotations

from playwright.sync_api import expect

from ui_helpers import visible_toast


def test_weekly_schedule_day_set_roundtrips(ui, ui_page, make_routine):
    """A weekly schedule is a SET of days: three of them ticked save one cron line, and read back
    from the server as the same three."""
    make_routine(slug="wkly")
    ui_page.goto(f"{ui.url}#/routine/wkly?tab=settings")
    ui_page.wait_for_selector("h2:has-text('Schedule')")
    freq = ui_page.locator("select", has=ui_page.locator('option[value="weekly"]')).first
    freq.select_option("weekly")
    chips = ui_page.locator(".day-chip input")
    expect(chips).to_have_count(7)
    expect(chips.nth(1)).to_be_checked()          # Monday is the default set
    chips.nth(3).check()                          # Wednesday
    chips.nth(5).check()                          # Friday
    ui_page.locator(".accept-bar [data-accept]").click()
    expect(visible_toast(ui_page)).to_contain_text("accepted")

    ui_page.goto(f"{ui.url}#/routine/wkly?tab=settings")
    ui_page.wait_for_selector(".day-chip input")
    chips = ui_page.locator(".day-chip input")
    for i in range(7):
        if i in (1, 3, 5):
            expect(chips.nth(i)).to_be_checked()
        else:
            expect(chips.nth(i)).not_to_be_checked()
