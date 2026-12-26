"""The week schedule draws each fire as long as its routine's runs take: the mean of its newest
five, true to scale against the width of a day."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from ui_helpers import open_week

HALF_HOUR = 1800         # what the newest runs of each case take on average


@pytest.mark.parametrize("runs", [[900, 2700], [43_200, 600, 1200, 1800, 2400, 3000]],
                         ids=["two-runs", "an-old-long-run-before-the-newest-five"])
def test_a_fires_bar_is_the_mean_of_the_newest_runs_to_scale(ui, ui_page, runs):
    """One long run outside the window does not stretch the bar, whose own title says how many runs
    it stands for."""
    for day, elapsed_s in enumerate(runs, start=9):
        ui.seed_run("uir", f"202607{day:02}-070000", "finished", elapsed_s=elapsed_s)
    ui_page.goto(f"{ui.url}/#/routines")
    open_week(ui_page)
    bar = ui_page.locator(".weekpanel .wg-bar").first
    expect(bar).to_be_visible()
    day_px = ui_page.locator(".weekpanel svg.wg").bounding_box()["width"] / 7
    want = HALF_HOUR / 86_400 * day_px
    assert want > 2, "a bar is never drawn under 2 px, so a smaller one would prove no scale"
    assert abs(float(bar.get_attribute("width")) - want) < 0.5
    assert f"over {min(len(runs), 5)} runs" in (bar.locator("title").text_content() or "")
    expect(ui_page.locator(".weekpanel .wg-names")).to_contain_text("Test uir")
