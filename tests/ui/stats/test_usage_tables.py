"""The Stats page's tables of what the fleet uses: runs, utils and the length of each recipe."""

from datetime import UTC, datetime

from playwright.sync_api import expect

from helpers import write_usage_stream
from run_builders import git_in
from ui_helpers import held_requests, round_trip, until


def _git(d, *args, date="2026-07-01T10:00:00+00:00"):
    git_in(d, *args, date=date)
    return git_in(d, "rev-parse", "HEAD", check=False).stdout.strip()


def test_stats_utils_table(ui, ui_page):
    """The Stats tab answers the per-util questions: executed / ok / syntax errors /
    permission denials, first & last execution — and 'never' for an idle util."""
    ui.seed_run("uir", "20260715-100000", "finished", summary="ok")
    write_usage_stream(ui.routines, [
        {"routine": "uir", "run_id": "uir:20260715-100000", "depth": 0, "status": "ok",
         "turns": 3, "tokens": 900, "ts": "2026-07-15T10:05:00+00:00",
         "utils": {"dir-tree": {"ok": 3, "usage_error": 1, "denied": 2}}},
    ])
    ui_page.goto(f"{ui.url}/#/stats")
    section = ui_page.locator(".stat-section", has=ui_page.get_by_role(
        "heading", name="Global utils"))
    expect(section).to_be_visible()
    row = section.locator("tr", has_text="dir-tree")
    cells = row.locator("td")
    expect(cells.nth(3)).to_have_text("4")            # executed = ok + errors + syntax
    expect(cells.nth(4)).to_contain_text("3 (75%)")   # ok share
    expect(cells.nth(6)).to_have_text("1")            # syntax err (exit 2)
    expect(cells.nth(7)).to_have_text("2")            # denied (permission problems)
    expect(cells.nth(10)).to_have_text("2026-07-15")  # first executed
    expect(cells.nth(11)).to_have_text("2026-07-15")  # last executed
    # a seeded util that never ran is honest about it
    never = section.locator("tr", has_text="vision")
    expect(never.first.locator("td").nth(3)).to_have_text("never")


def test_stats_compression_table(ui, ui_page):
    """The Stats tab answers what the engine's output compression actually bought this
    routine — applied previews against attempts, the estimated saving, and the REJECTIONS,
    marked when they outnumber the applications: a refused result costs the run the same
    compressor time as a kept one and buys nothing. A measurement, not a setting: there is no
    per-routine mode column."""
    ui.seed_run("uir", "20260715-100000", "finished", summary="ok")
    write_usage_stream(ui.routines, [
        {"routine": "uir", "run_id": "uir:20260715-100000", "depth": 0, "status": "ok",
         "turns": 3, "tokens": 900, "ts": "2026-07-15T10:05:00+00:00",
         "compression": {"applied": 1, "fallback": 3, "unchanged": 2, "skipped": 20,
                         "tokens_saved": 410, "ms": 4200.0}},
    ])
    ui_page.goto(f"{ui.url}/#/stats")
    section = ui_page.locator(".stat-section", has=ui_page.get_by_role(
        "heading", name="Output compression by routine"))
    expect(section).to_be_visible()
    cells = section.locator("tr", has_text="uir").locator("td")
    expect(section.locator("th", has_text="mode")).to_have_count(0)
    expect(cells.nth(2)).to_have_text("26")           # candidates: every outcome
    expect(cells.nth(3)).to_have_text("6")            # attempts: the compressor ran
    expect(cells.nth(4)).to_contain_text("1 (17%)")   # applied, with the hit rate
    expect(cells.nth(5)).to_have_text("410")          # the estimated saving
    expect(cells.nth(6)).to_have_class("num warn")    # 3 rejected vs 1 applied
    expect(section).to_contain_text("not a billing reading")


def test_stats_compression_links_only_a_routine_that_is_there(ui, ui_page):
    """The usage stream outlives a routine, so a row may name an archived one: it has no page."""
    ui.seed_run("uir", "20260715-100000", "finished", summary="ok")
    tally = {"applied": 1, "fallback": 0, "unchanged": 0, "skipped": 0, "tokens_saved": 10, "ms": 1.0}
    write_usage_stream(ui.routines, [
        {"routine": slug, "run_id": f"{slug}:20260715-100000", "depth": 0, "status": "ok",
         "turns": 3, "ts": "2026-07-15T10:05:00+00:00", "compression": tally}
        for slug in ("uir", "gone")])
    ui_page.goto(f"{ui.url}/#/stats")
    section = ui_page.locator(".stat-section", has=ui_page.get_by_role(
        "heading", name="Output compression by routine"))
    expect(section.get_by_role("link", name="uir")).to_have_attribute("href", "#/routine/uir")
    gone = section.locator("tbody tr", has_text="gone")
    expect(gone).to_have_count(1)
    expect(gone.locator("a")).to_have_count(0)


def test_leaving_stats_takes_the_chart_tooltip_with_it(ui, ui_page):
    """The tooltip is one node of the PAGE, so nothing but the view's teardown takes it away."""
    ui.seed_run("uir", datetime.now(UTC).strftime("%Y%m%d-%H%M%S"), "finished", summary="ok",
                usage={"in": 1000, "out": 500})
    ui_page.goto(f"{ui.url}/#/stats")
    ui_page.locator(".chart-svg").first.locator('rect[fill="transparent"]').last.hover()
    expect(ui_page.locator(".chart-tip")).to_be_visible()
    ui_page.evaluate("location.hash = '#/help'")
    expect(ui_page.locator("#view h1")).to_have_text("Help")
    expect(ui_page.locator(".chart-tip")).to_be_hidden()


def test_a_stats_read_overtaken_by_a_refresh_does_not_paint(ui, ui_page):
    """Two reads in flight: the one begun last is the page's, however late the other answers."""
    ui.seed_run("uir", "20260715-100000", "finished", summary="ok")
    ui_page.goto(f"{ui.url}/#/stats")
    total = ui_page.locator(".stat", has_text="total runs").locator(".v")
    expect(total).to_have_text("1")
    with held_requests(ui_page, "**/api/stats") as held:
        refresh = ui_page.get_by_role("button", name="↻ refresh")
        refresh.click()
        refresh.click()
        until(lambda: len(held) == 2, what="both reads to be asked for", page=ui_page)
        body = held[0].fetch().json()

        def answer(route, runs: int) -> None:
            route.fulfill(json={**body, "totals": {**body["totals"], "runs": runs}})

        answer(held.pop(), 22)
        expect(total).to_have_text("22")
        older = held.pop()
        answer(older, 11)
        older.request.response()
    round_trip(ui_page)
    expect(total).to_have_text("22")


def test_stats_compression_table_is_honest_when_nothing_is_counted(ui, ui_page):
    """A section that vanishes reads exactly like a section that says zero. With no
    counted run the heading stays and says what is missing."""
    ui.seed_run("uir", "20260715-100000", "finished", summary="ok")
    ui_page.goto(f"{ui.url}/#/stats")
    section = ui_page.locator(".stat-section", has=ui_page.get_by_role(
        "heading", name="Output compression by routine"))
    expect(section).to_contain_text("no counted run yet")


def test_stats_recipe_length_section(ui, ui_page):
    """Each routine's recipe length is a bar of its own, with a chip for the trend against what its
    git history held a month before (F371)."""
    d = ui.routine_dir("uir")
    _git(d, "init", "-q")
    (d / "main.md").write_text("# recipe v1\n", encoding="utf-8")
    _git(d, "add", "-A")
    # committed well over 30 days before any plausible test run date → the baseline
    _git(d, "commit", "-qm", "scaffold", date="2026-07-01T10:00:00+00:00")
    (d / "main.md").write_text("# recipe v2\n" + "instruction prose. " * 40,
                               encoding="utf-8")
    ui.seed_run("uir", "20260715-100000", "finished", summary="ok")
    ui_page.goto(f"{ui.url}/#/stats")
    section = ui_page.locator(".stat-section", has=ui_page.get_by_role(
        "heading", name="Recipe length by routine"))
    expect(section).to_be_visible()
    row = section.locator("tr", has_text="uir")
    expect(row.locator(".recipe-bar")).to_be_visible()   # the bar renders
    expect(row).to_contain_text("↑ growing")             # v2 ≫ v1: the trend chip
