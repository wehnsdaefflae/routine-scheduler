"""Harness smoke: the console boots in a real browser — app shell renders, API auth via
the pre-seeded token works, and no uncaught JS error fires on the dashboard.
"""

import re

from playwright.sync_api import expect

from rsched.config import ServerConfig
from rsched.scheduling import pause
from ui_helpers import open_week


def test_dashboard_renders(ui, ui_page):
    ui.seed_run("uir", "20260714-070000", "finished", summary="all done")
    ui_page.goto(f"{ui.url}/#/routines")
    ui_page.wait_for_selector("h1:has-text('Routines')")
    expect(ui_page.locator("body")).to_contain_text("Test uir")
    assert "rsched" in ui_page.title().lower()


def _day_width(ui_page):
    """The rendered width of one day column — the strip is pixel-true with a dynamic day
    width (two days fill the visible strip, the rest scroll), so scale expectations are
    computed from the layout instead of a pinned constant."""
    return ui_page.locator(".weekpanel svg.wg").bounding_box()["width"] / 7


def test_week_panel_shows_avg_runtime(ui, ui_page):
    """The "this week" strip renders each fire as a duration BAR whose width is the mean run
    wall-clock drawn true to scale against a day's width, floored at 2px; the routine's name
    sits in the lane's name column. 1800s + 1800s → avg 30m → (1800/86400) of a day column
    wide."""
    ui.seed_run("uir", "20260713-070000", "finished", elapsed_s=1800)
    ui.seed_run("uir", "20260714-070000", "finished", elapsed_s=1800)
    ui_page.goto(f"{ui.url}/#/routines")
    open_week(ui_page)
    # uir's Monday cron puts it in the week grid; fires are bars, identity is the name column
    expect(ui_page.locator(".weekpanel svg.wg")).to_be_visible()
    bar = ui_page.locator(".weekpanel .wg-bar").first
    expect(bar).to_be_visible()
    want = 1800 / 86400 * _day_width(ui_page)   # 30 min to scale against a 24h day column
    assert want > 2, "the expectation must sit above the 2px floor to prove the scale"
    assert abs(float(bar.get_attribute("width")) - want) < 0.5
    expect(ui_page.locator(".weekpanel .wg-names")).to_contain_text("Test uir")


def test_week_panel_avg_is_5_run_moving_average(ui, ui_page):
    """F210: the week-strip bar is a 5-run MOVING average, so a stale long run outside the last
    five no longer drags the bar. Oldest run = 12h (43200s); the most recent five = 1800s each.
    A whole-window mean would be huge; the 5-run window keeps it at 30m to scale."""
    ui.seed_run("uir", "20260709-070000", "finished", elapsed_s=43200)   # stale, must be excluded
    for day in ("10", "11", "12", "13", "14"):
        ui.seed_run("uir", f"202607{day}-070000", "finished", elapsed_s=1800)
    ui_page.goto(f"{ui.url}/#/routines")
    open_week(ui_page)
    expect(ui_page.locator(".weekpanel svg.wg")).to_be_visible()
    bar = ui_page.locator(".weekpanel .wg-bar").first
    expect(bar).to_be_visible()
    # last 5 avg = 30m; the 12h run is outside the window (it would be ~14× wider)
    assert abs(float(bar.get_attribute("width")) - 1800 / 86400 * _day_width(ui_page)) < 0.5
    # the "over N runs" provenance moved into the bar's own hover title (the legend is retired)
    assert re.search(r"over 5 runs",
                     ui_page.locator(".weekpanel .wg-bar title").first.text_content() or "")


def test_pause_scheduling_toggle(ui, ui_page):
    """D34: the dashboard's pause control drops the durable pause sentinel — the loud
    warn banner appears (owning the resume control, the head button hides), and resume
    clears it again. Run-now stays available throughout (option A semantics)."""
    ui_page.goto(f"{ui.url}/#/routines")
    ui_page.wait_for_selector("h1:has-text('Routines')")
    ui_page.click("button:has-text('pause scheduling')")
    expect(ui_page.locator(".panel.warn")).to_contain_text("Scheduling is paused")
    expect(ui_page.locator(".panel.warn")).to_contain_text("active routines pause after their current turn")
    expect(ui_page.locator(".panel.warn")).to_contain_text("not individual pauses")
    ui_page.click("button:has-text('resume scheduling')")
    expect(ui_page.locator("body")).not_to_contain_text("Scheduling is paused")
    expect(ui_page.locator("button:has-text('pause scheduling')")).to_be_visible()


def test_the_pause_notice_names_a_drain_and_the_operator_can_take_it_over(ui, ui_page):
    """A pause a drain holds is lifted by that drain: the notice says whose it is, and the pause
    button stays, because clicking it is how the operator keeps scheduling paused."""
    pause.hold(ServerConfig(routines_home=ui.routines), "gateway")
    ui_page.goto(f"{ui.url}/#/routines")
    notice = ui_page.locator(".panel.warn")
    expect(notice).to_contain_text("held by gateway")
    ui_page.click("button:has-text('pause scheduling')")
    expect(notice).to_contain_text("not individual pauses")
    expect(notice).not_to_contain_text("held by")
    expect(ui_page.locator("button:has-text('pause scheduling')")).to_be_hidden()


def test_a_malformed_link_still_routes(ui, ui_page):
    """The breadcrumb decodes each segment of the hash, and decodeURIComponent THROWS on a
    broken escape — before the route's own error handling, so a truncated or hand-typed link
    (`%E0%A4%A`) left the skeleton up for good and an uncaught URIError behind. The crumb now
    shows such a segment as typed, and the view renders."""
    ui_page.goto(f"{ui.url}/#/help/%E0%A4%A")
    expect(ui_page.locator("#view h1")).to_have_text("Help")
    expect(ui_page.locator("#crumbs")).to_contain_text("%E0%A4%A")
    # a well-formed escape still reads decoded
    ui_page.evaluate("location.hash = '#/library/rule%2Fx'")
    expect(ui_page.locator("#crumbs")).to_contain_text("rule/x")


def test_daemon_lamp_shows_restart_pending(ui, ui_page):
    """msg-12: a pending self-update restart no longer blocks work — it waits for a quiet gap —
    so the operator needs to SEE that one is queued rather than meet a surprise bounce. /api/status
    reports `restart_requested` from the sentinel; the daemon lamp then carries the amber
    `restart-pending` class and a title that explains it."""
    sentinel = ui.routines / ".control" / "restart.request"
    sentinel.parent.mkdir(parents=True, exist_ok=True)
    sentinel.write_text("{}", encoding="utf-8")
    ui_page.goto(f"{ui.url}/#/routines")
    dot = ui_page.locator("#daemon-dot")
    expect(dot).to_have_class(re.compile(r"restart-pending"))
    expect(dot).to_have_attribute("title", re.compile("a restart is pending"))
    # the lamp's tooltip also names the build and the server's time zone, which left the rail
    expect(dot).to_have_attribute("title", re.compile(r"rsched \d+\.\d+\.\d+.*\n.*time zone"))
