"""What one run costs, on the development page of its routine: the figure, and how much history it
was read from."""

from __future__ import annotations

from playwright.sync_api import expect

from helpers import measured_run, write_usage_stream

RUNS = 10


def _runs(n: int = RUNS) -> list[dict]:
    return [measured_run(i, slug="uir", volume=4_000_000) for i in range(1, n + 1)]


def test_the_panel_names_what_one_run_costs(ui, ui_page):
    """The figure a budget is set in, on screen: the median over its recent runs, saying how
    many that is, and the window pair the trend flag judges."""
    write_usage_stream(ui.routines, _runs())
    ui_page.goto(f"{ui.url}/#/changes/uir")

    expect(ui_page.locator("#sec-cost")).to_have_count(1)
    expect(ui_page.locator("#sec-cost")).to_have_text("Per-run cost")
    figure = ui_page.locator("[data-cost-typical]")
    expect(figure).to_have_count(1)
    expect(figure).to_contain_text("4.00M volume")
    expect(figure).to_contain_text("20 turns")
    expect(figure).to_contain_text("per run")
    expect(ui_page.locator(".cost-panel .sub")).to_contain_text(f"median over its last {RUNS} run")

    for window in ("baseline", "recent"):
        row = ui_page.locator(f"[data-cost-window='{window}']")
        expect(row).to_have_count(1)
        expect(row).to_contain_text("4.00M")


def test_the_headline_says_how_much_history_it_read(ui, ui_page):
    """What the panel must never do is answer for runs outside its own window without saying
    so: a routine with more history than the window shows the bounded median AND names the two
    counts, so a reader can tell which runs the figure is about."""
    old = [measured_run(i, slug="uir", volume=40_000_000) for i in range(1, 6)]
    recent = [measured_run(i, slug="uir", volume=4_000_000) for i in range(6, 21)]
    write_usage_stream(ui.routines, [*old, *recent])
    ui_page.goto(f"{ui.url}/#/changes/uir")

    figure = ui_page.locator("[data-cost-typical]")
    expect(figure).to_have_count(1)
    expect(figure).to_contain_text("4.00M volume")        # not the 40M of the older runs
    sub = ui_page.locator(".cost-panel .sub")
    expect(sub).to_contain_text("median over its last ")
    expect(sub).to_contain_text(" of 20")


def test_a_short_history_names_the_window_it_does_not_fill(ui, ui_page):
    """Three runs do not make the ten-run median: the panel names both counts. A routine that
    fills the window is not told it falls short of it."""
    write_usage_stream(ui.routines, _runs(3))
    ui_page.goto(f"{ui.url}/#/changes/uir")
    sub = ui_page.locator(".cost-panel .sub")
    expect(sub).to_contain_text("median over its last 3 runs · fewer than the 10 it is read over")

    write_usage_stream(ui.routines, _runs(10))
    ui_page.reload()
    expect(sub).to_contain_text("median over its last 10 runs")
    expect(sub).not_to_contain_text("fewer than")


def test_runs_without_a_measured_volume_show_no_figure(ui, ui_page):
    """The server's median of nothing is 0, and an unmeasured run is no reading: the volume is a
    dash in the headline and in the windows, while the turns stand."""
    write_usage_stream(ui.routines, [{**run, "volume": None} for run in _runs(3)])
    ui_page.goto(f"{ui.url}/#/changes/uir")
    expect(ui_page.locator("[data-cost-typical]")).to_contain_text("— volume · 20 turns")
    sub = ui_page.locator(".cost-panel .sub")
    expect(sub).to_contain_text("3 unmeasured")
    expect(sub).to_contain_text("dearest — volume")
    recent = ui_page.locator("[data-cost-window='recent']")
    expect(recent.locator("td[data-label='volume']")).to_have_text("—")
    expect(recent.locator("td[data-label='turns']")).to_have_text("20")


def test_a_routine_that_never_ran_says_so(ui, ui_page):
    """No usage stream at all: the panel reports no reading rather than rendering zeros."""
    ui_page.goto(f"{ui.url}/#/changes/uir")
    empty = ui_page.locator("[data-cost='no-runs']")
    expect(empty).to_have_count(1)
    expect(empty).to_contain_text("no run in the usage stream yet")
