"""The day ribbon at the head of the Routines page: a bar per run of the last 24 hours, and counts
that lead to the runs they count."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from playwright.sync_api import expect

from ui_helpers import elapse, watch_requests

LAPTOP = {"width": 1425, "height": 900}
RUNS = re.compile("/api/runs")
RUNS_WINDOW_MS = 21_000      # over the ribbon's least time between two reads of the runs


def _recent_run(ui, state: str) -> str:
    """One run of the last hours; returns its start."""
    ts = (datetime.now(UTC) - timedelta(hours=2)).strftime("%Y%m%d-%H%M%S")
    ui.seed_run("uir", ts, state, elapsed_s=600)
    return ts


def test_a_failed_run_is_drawn_and_its_count_leads_to_it(ui, ui_page):
    """The bar of one run is a few pixels wide, so the count beside the band is the way in: it links
    to the newest run it counts."""
    ts = _recent_run(ui, "failed")
    ui_page.set_viewport_size(LAPTOP)
    ui_page.goto(f"{ui.url}/#/routines")
    expect(ui_page.locator(".ribbon-track svg .rb-run").first).to_be_visible()
    link = ui_page.locator('.ribbon-summary a[href^="#/run/"]')
    expect(link).to_have_text("1 failed")
    link.click()
    ui_page.wait_for_url(f"{ui.url}/#/run/uir:{ts}")


def test_a_resize_draws_the_band_anew_without_a_read(ui, ui_page):
    """A new width changes the band's geometry and none of its runs: it is drawn for the width it
    has, from the runs the page holds. A band left as drawn would stand there stretched."""
    _recent_run(ui, "finished")
    ui_page.clock.install()
    ui_page.set_viewport_size(LAPTOP)
    ui_page.goto(f"{ui.url}/#/routines")
    expect(ui_page.locator(".ribbon-summary")).to_contain_text("1 run in 24h")
    ui_page.wait_for_load_state("networkidle")
    runs = watch_requests(ui_page, RUNS)
    ui_page.set_viewport_size({"width": 1100, "height": 900})
    elapse(ui_page, RUNS_WINDOW_MS)
    track, drawn = ui_page.evaluate(
        "() => [document.querySelector('.ribbon-track').clientWidth,"
        " document.querySelector('.ribbon-track svg').viewBox.baseVal.width]")
    assert drawn == track, f"the band is drawn for {drawn}px in a {track}px track"
    expect(ui_page.locator(".ribbon-track .rb-run")).to_have_count(1)
    assert not runs, f"a resize read the run list again: {runs}"
