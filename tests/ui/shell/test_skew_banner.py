"""The reload banner follows the server's verdict (`build_skew` on `/api/status`): the page is
served from the disk and can be newer than the process that answers it, which only a restart of the
process mends."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from ui_helpers import held_requests, round_trip, until

STATUS = re.compile(r"/api/status$")
RESTART = re.compile(r"/api/settings/restart$")
SERVER, PAGE = "fab9f46 2026-10-19", "392379e 2026-10-19"


def _open(ui, page, **status):
    """The Routines page with `status` merged into the real answer; returns the banner."""
    def handler(route):
        got = route.fetch()
        route.fulfill(response=got, json={**got.json(), "build": SERVER, **status})

    page.route(STATUS, handler)
    page.goto(f"{ui.url}/#/routines")
    page.wait_for_selector("table.list")
    return page.locator("#skew-banner")


def test_a_newer_page_names_both_builds_and_restarts_the_server(ui, ui_page):
    """The button asks the SERVER to restart, because a reload would fetch what the browser has. One
    press asks once, however fast it is repeated, and the banner then says what the restart waits
    for."""
    banner = _open(ui, ui_page, disk_build=PAGE, build_skew=True, restart_requested=False)
    expect(banner).to_contain_text("newer than the server")
    expect(banner).to_contain_text("392379e")
    expect(banner).to_contain_text("fab9f46")
    expect(banner).to_contain_text("Reloading cannot fix this one")
    button = banner.locator("button").first
    expect(button).to_contain_text("restart the server")
    with held_requests(ui_page, RESTART) as held:
        button.dblclick()
        until(lambda: held, what="the restart request", page=ui_page)
        round_trip(ui_page)
        assert [r.request.method for r in held] == ["POST"]
        held.pop().fulfill(json={"ok": True, "active_runs": 2, "parked": 0})
    expect(button).to_contain_text("restart requested")
    expect(banner).to_contain_text("queued behind 2 active run(s)")


def test_a_restart_that_is_already_waiting_is_not_offered_again(ui, ui_page):
    """The request outlives the page, so a console opened after it shows the waiting and no button
    that would ask twice."""
    banner = _open(ui, ui_page, disk_build=PAGE, build_skew=True, restart_requested=True)
    button = banner.locator("button").first
    expect(button).to_contain_text("restart already requested")
    expect(button).to_be_disabled()
    expect(banner).to_contain_text("waiting for a quiet moment")


def test_two_equal_builds_show_no_banner(ui, ui_page):
    """The usual case: a banner that always stands is one nobody reads."""
    expect(_open(ui, ui_page, disk_build=SERVER, build_skew=False)).to_be_hidden()
