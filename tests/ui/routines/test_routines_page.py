"""The Routines page acts only while it is on screen, and offers its controls once there is a fleet."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta

from playwright.sync_api import expect

from ui_helpers import hold_requests, open_menu, until, watch_requests

BUS = "(event) => window.dispatchEvent(new CustomEvent('rsched-bus', { detail: { event } }))"


def _leave(page) -> None:
    page.evaluate("location.hash = '#/help'")
    page.wait_for_selector("#view h1:text-is('Help')")


def test_a_run_started_as_you_leave_does_not_pull_you_to_it(ui, ui_page):
    """"Run now" opens the run it started, but only for a reader still on the page."""
    held = hold_requests(ui_page, "**/api/routines/uir/run")
    ui_page.goto(f"{ui.url}/#/routines")
    ui_page.locator('button[title="run now"]').first.click()
    until(lambda: held, what="the run to be asked for", page=ui_page)
    _leave(ui_page)
    held[0].fulfill(status=200, content_type="application/json",
                    body='{"run_id": "uir:20260714-070000"}')
    ui_page.wait_for_timeout(600)
    assert ui_page.url.endswith("#/help"), f"pulled to {ui_page.url}"


def test_the_ribbons_queued_read_dies_with_the_page(ui, ui_page):
    """A run event queues one read of the run list, up to 20 s ahead."""
    ui_page.add_init_script("""(() => {
      const real = window.setTimeout.bind(window);      // the queue's wait, made short enough to see
      window.setTimeout = (fn, ms, ...rest) => real(fn, ms > 10000 ? 1500 : ms, ...rest);
    })()""")
    ui_page.goto(f"{ui.url}/#/routines")
    expect(ui_page.locator(".ribbon-summary")).to_contain_text("in 24h")
    runs = re.compile(r"/api/runs\?limit=200")
    seen = watch_requests(ui_page, runs)
    ui_page.evaluate(BUS, "run_state")
    until(lambda: seen, what="the queued read on a mounted page", page=ui_page)

    ui_page.evaluate(BUS, "run_state")
    _leave(ui_page)
    after = watch_requests(ui_page, runs)
    ui_page.wait_for_timeout(2500)
    assert not after, f"the ribbon read the runs for a page nobody is on: {after}"


def test_the_filters_appear_with_the_first_routine(ui, ui_page):
    """A page opened on an empty fleet has nothing to filter; the first routine brings the controls."""
    empty = [True]

    def routines(route):
        if empty[0]:
            route.fulfill(status=200, content_type="application/json", body="[]")
        else:
            route.continue_()

    ui_page.route(re.compile(r"/api/routines$"), routines)
    ui_page.goto(f"{ui.url}/#/routines")
    expect(ui_page.locator(".empty")).to_contain_text("No routines yet")
    empty[0] = False
    ui_page.evaluate(BUS, "routine_changed")
    expect(ui_page.locator("table.list a[href='#/routine/uir']")).to_be_visible()
    open_menu(ui_page)
    expect(ui_page.locator('.filterbar [data-state="failed"]')).to_be_visible()


def test_a_run_live_for_days_is_still_on_the_ribbon(ui, ui_page):
    """A live run reaches to now however little of it was active: one that has waited on an answer
    since before the band begins is the last one that may drop out of the count."""
    long_ago = (datetime.now(UTC) - timedelta(days=3)).isoformat()
    ui_page.route(re.compile(r"/api/runs\?limit=200"), lambda route: route.fulfill(
        status=200, content_type="application/json", body=json.dumps([
            {"run_id": "uir:20260714-070000", "routine": "uir", "ts": long_ago,
             "state": "waiting_user", "elapsed_s": 90},
            {"run_id": "uir:20260714-060000", "routine": "uir", "ts": long_ago,
             "state": "finished", "elapsed_s": 90}])))
    ui_page.goto(f"{ui.url}/#/routines")
    expect(ui_page.locator(".ribbon-summary")).to_have_text("1 run in 24h · 1 running")
