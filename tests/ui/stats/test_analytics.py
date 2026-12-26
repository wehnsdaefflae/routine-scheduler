"""Run-analytics surfaces in the real console: Recipe health in a routine's DEVELOPMENT view
(#/changes/<slug> — version buckets, regression banner, one-click roll-back, the cautions' tallies;
it left the production routine page, which keeps one line pointing there) and the Stats tab's
per-util execution table — driven end to end, asserting both the DOM and what landed on disk.
"""

from datetime import UTC, datetime

from playwright.sync_api import expect

from helpers import seed_local_reminders, write_usage_stream
from run_builders import git_in
from ui_helpers import confirm_modal, hold_requests, unfold, until, visible_toast


def _git(d, *args, date="2026-07-01T10:00:00+00:00"):
    git_in(d, *args, date=date)
    return git_in(d, "rev-parse", "HEAD", check=False).stdout.strip()


def test_recipe_health_untracked_note(ui, ui_page):
    """The fixture routine has no git history — the card says so instead of pretending."""
    ui_page.goto(f"{ui.url}/#/changes/uir")
    expect(ui_page.get_by_text("recipe versions aren't tracked")).to_be_visible()


def test_recipe_health_buckets_regression_and_rollback(ui, ui_page):
    """A versioned routine shows its version buckets; a clearly-worse newest version
    raises the regression banner; the roll-back button restores the recipe on disk."""
    d = ui.routine_dir("uir")
    _git(d, "init", "-q")
    (d / "main.md").write_text("# recipe v1\n", encoding="utf-8")
    _git(d, "add", "-A")
    _git(d, "commit", "-qm", "scaffold", date="2026-07-01T10:00:00+00:00")
    (d / "main.md").write_text("# recipe v2 (improver)\n", encoding="utf-8")
    _git(d, "add", "-A")
    v2 = _git(d, "commit", "-qm", "recipe: sharpen the scan",
              date="2026-07-10T10:00:00+00:00")
    write_usage_stream(ui.routines, [
        # five clean legacy runs under v1 (date-mapped) …
        *[{"routine": "uir", "run_id": f"uir:2026070{i}-070000", "depth": 0,
           "status": "ok", "turns": 8, "tokens": 4000,
           "ts": f"2026-07-0{i}T07:10:00+00:00"} for i in range(2, 7)],
        # … then three stamped failures under v2 → fail rate 0 → 1 (≥ +0.4): flagged
        *[{"routine": "uir", "run_id": f"uir:2026071{i}-070000", "depth": 0,
           "status": "failed", "turns": 8, "tokens": 4000, "recipe_commit": v2,
           "asks_deferred": 1, "ts": f"2026-07-1{i}T07:10:00+00:00"} for i in (1, 2, 3)],
    ])

    # the production page says it in one line, in the summons tone, and leads to the banner
    ui_page.goto(f"{ui.url}/#/routine/uir")
    line = ui_page.locator("[data-dev-line]")
    expect(line.locator("[data-recipe-flag]")).to_have_text("recipe regression flagged")
    expect(line).to_have_class("dev-line summons")
    unfold(ui_page)
    expect(ui_page.locator(".panel.err", has_text="possible regression")).to_have_count(0)
    line.click()

    banner = ui_page.locator(".panel.err", has_text="possible regression")
    expect(banner).to_contain_text("recipe: sharpen the scan")
    expect(banner).to_contain_text("fail rate jumped")
    expect(ui_page.locator("tr", has_text="recipe: sharpen the scan")).to_contain_text("current")
    expect(ui_page.locator("tr", has_text="scaffold")).to_contain_text("date-mapped")

    ui_page.get_by_role("button", name="↩ roll back this change").click()
    confirm_modal(ui_page, "roll back")
    expect(visible_toast(ui_page)).to_contain_text("recipe rolled back")
    assert (d / "main.md").read_text(encoding="utf-8") == "# recipe v1\n"
    # the revert is itself the new current version — the card re-rendered onto it
    expect(ui_page.locator("tr", has_text="recipe: revert to pre-")).to_contain_text("current")


def test_recipe_health_shows_the_process_overhead_median_per_version(ui, ui_page):
    """R4095: every run records how much of itself went to its own process, and the console
    rendered none of it. The version table carries that median beside the other two, with the
    fleet bar as its reference — a version over the bar is MARKED, and a version nothing
    measured says nothing rather than showing the best possible figure.
    """
    d = ui.routine_dir("uir")
    _git(d, "init", "-q")
    (d / "main.md").write_text("# recipe v1\n", encoding="utf-8")
    _git(d, "add", "-A")
    _git(d, "commit", "-qm", "scaffold", date="2026-07-01T10:00:00+00:00")
    (d / "main.md").write_text("# recipe v2 (improver)\n", encoding="utf-8")
    _git(d, "add", "-A")
    v2 = _git(d, "commit", "-qm", "recipe: cut the bookkeeping",
              date="2026-07-10T10:00:00+00:00")

    def run(i: int, day: str, share: float | None, commit: str = "") -> dict:
        rec = {"routine": "uir", "run_id": f"uir:{day}{i}-070000", "depth": 0, "status": "ok",
               "turns": 8, "tokens": 4000, "ts": f"{day[:4]}-{day[4:6]}-{day[6:]}T0{i}:10:00+00:00"}
        if commit:
            rec["recipe_commit"] = commit
        if share is not None:
            process = round(share * 40)
            rec["quality"] = {"overhead": {"task": 40 - process, "process": process,
                                           "friction": 0, "by_rule": 0, "process_share": share}}
        return rec

    write_usage_stream(ui.routines, [
        # v1 (date-mapped): unmeasured runs — the version has nothing to report
        *[run(i, "20260702", None) for i in (1, 2, 3)],
        # v2: a median of 0.55, well over the 0.27 bar
        *[run(i, "20260711", s, v2) for i, s in enumerate((0.5, 0.6, 0.55), start=1)],
    ])

    ui_page.goto(f"{ui.url}/#/changes/uir")
    head = ui_page.locator("table.list thead th", has_text="med. process")
    expect(head).to_have_count(1)

    current = ui_page.locator("tr", has_text="recipe: cut the bookkeeping")
    expect(current).to_have_count(1)
    cell = current.locator('td[data-label="med. process"]')
    expect(cell).to_have_count(1)
    expect(cell).to_have_text("55%")
    over = cell.locator(".health-over")
    expect(over).to_have_count(1)
    expect(over).to_have_attribute("title", "median of 3 measured run(s) of this version · bar 27%")

    unmeasured = ui_page.locator("tr", has_text="scaffold").locator(
        'td[data-label="med. process"]')
    expect(unmeasured).to_have_count(1)
    expect(unmeasured).to_have_text("—")
    expect(unmeasured.locator(".health-over")).to_have_count(0)


def test_recipe_health_dashes_a_volume_no_run_recorded(ui, ui_page):
    """The served median is 0 with nothing behind it, which would read as the leanest version."""
    d = ui.routine_dir("uir")
    _git(d, "init", "-q")
    (d / "main.md").write_text("# recipe v1\n", encoding="utf-8")
    _git(d, "add", "-A")
    _git(d, "commit", "-qm", "scaffold")
    (d / "main.md").write_text("# recipe v2\n", encoding="utf-8")
    _git(d, "add", "-A")
    v2 = _git(d, "commit", "-qm", "recipe: measure it", date="2026-07-10T10:00:00+00:00")
    run = {"routine": "uir", "depth": 0, "status": "ok", "turns": 8, "tokens": 4000}
    write_usage_stream(ui.routines, [
        {**run, "run_id": "uir:20260702-070000", "ts": "2026-07-02T07:10:00+00:00"},
        {**run, "run_id": "uir:20260711-070000", "ts": "2026-07-11T07:10:00+00:00",
         "recipe_commit": v2, "volume": 5000},
        {**run, "run_id": "uir:20260712-070000", "ts": "2026-07-12T07:10:00+00:00",
         "recipe_commit": v2}])
    ui_page.goto(f"{ui.url}/#/changes/uir")

    def volume(change):
        return ui_page.locator("tr", has_text=change).locator('td[data-label="med. volume"]')

    expect(volume("recipe: measure it")).to_have_text("5.0k")
    expect(volume("recipe: measure it")).to_have_attribute(
        "title", "median of 1 run(s) of this version that recorded a volume")
    expect(volume("scaffold")).to_have_text("—")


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


def test_stats_shows_unpriced_usage_as_a_dash_and_never_as_zero_dollars(ui, ui_page):
    """A route no price is recorded for processed the context all the same; $0.00 would call it
    free. The same holds for the month it falls in; a priced run beside it keeps its figure."""
    ui.seed_run("uir", "20260715-100000", "finished", summary="ok", usage={"in": 1000, "out": 500})
    write_usage_stream(ui.routines, [
        {"routine": "uir", "run_id": "uir:20260615-100000", "depth": 0, "status": "ok", "turns": 3,
         "volume": 2_000_000, "notional_cost": 2.0, "ts": "2026-06-15T10:05:00+00:00"},
        {"routine": "uir", "run_id": "uir:20260715-100000", "depth": 0, "status": "ok", "turns": 3,
         "volume": 1500, "ts": "2026-07-15T10:05:00+00:00"}])
    ui_page.goto(f"{ui.url}/#/stats")
    expect(ui_page.locator(".stat", has_text="notional cost").locator(".v")).to_have_text("—")
    by_kind = ui_page.locator(".stat-section", has=ui_page.get_by_role("heading", name="By kind"))
    row = by_kind.locator("tbody tr", has_text="routine")
    expect(row.locator("td").nth(4)).to_have_text("1.5k")
    expect(row.locator("td").nth(6)).to_have_text("—")
    monthly = ui_page.locator(".stat-section", has=ui_page.get_by_role(
        "heading", name="Monthly spend by routine")).locator("tbody tr", has_text="uir")
    expect(monthly.locator("td.num")).to_have_text(["2.00M · $2.00", "1.5k · —"])


def test_stats_shows_a_free_route_as_zero_and_says_what_a_sum_leaves_out(ui, ui_page):
    """A price of 0 is a figure: the run and its month read $0.00. A sum over a priced and an
    unpriced run names the one it could not count."""
    ui.seed_run("uir", "20260715-100000", "finished", summary="ok",
                usage={"in": 1000, "out": 500, "notional": 0.0})
    write_usage_stream(ui.routines, [
        {"routine": "uir", "run_id": "uir:20260615-100000", "depth": 0, "status": "ok", "turns": 3,
         "volume": 2_000_000, "notional_cost": 2.0, "ts": "2026-06-15T10:05:00+00:00"},
        {"routine": "uir", "run_id": "uir:20260616-100000", "depth": 0, "status": "ok", "turns": 3,
         "volume": 1_000_000, "ts": "2026-06-16T10:05:00+00:00"},
        {"routine": "uir", "run_id": "uir:20260715-100000", "depth": 0, "status": "ok", "turns": 3,
         "volume": 1500, "notional_cost": 0.0, "ts": "2026-07-15T10:05:00+00:00"}])
    ui_page.goto(f"{ui.url}/#/stats")
    tile = ui_page.locator(".stat", has_text="notional cost")
    expect(tile.locator(".v")).to_have_text("$0.00")
    expect(tile.locator(".s")).to_have_text("at list price")
    by_kind = ui_page.locator(".stat-section", has=ui_page.get_by_role("heading", name="By kind"))
    notional = by_kind.locator("tbody tr", has_text="routine").locator("td").nth(6)
    expect(notional).to_have_text("$0.00")
    monthly = ui_page.locator(".stat-section", has=ui_page.get_by_role(
        "heading", name="Monthly spend by routine")).locator("tbody tr", has_text="uir")
    expect(monthly.locator("td.num")).to_have_text(
        ["3.00M · $2.00 + 1 unpriced", "1.5k · $0.00"])

    ui.seed_run("uir", "20260716-100000", "finished", summary="ok",
                usage={"in": 1000, "out": 500, "notional": 3.0})
    ui.seed_run("uir", "20260717-100000", "finished", summary="ok", usage={"in": 1000, "out": 500})
    ui_page.get_by_role("button", name="↻ refresh").click()
    expect(tile.locator(".v")).to_have_text("$3.00")
    expect(tile.locator(".s")).to_have_text("at list price · 1 run unpriced")
    expect(notional).to_have_text("$3.00 + 1 unpriced")
    expect(notional).to_have_attribute(
        "title", "1 run used tokens at no recorded price and adds nothing to this figure")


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
    held = hold_requests(ui_page, "**/api/stats")
    refresh = ui_page.get_by_role("button", name="↻ refresh")
    refresh.click()
    refresh.click()
    until(lambda: len(held) == 2, what="both reads to be asked for", page=ui_page)
    older, newer = held
    body = older.fetch().json()

    def answer(route, runs: int) -> None:
        route.fulfill(json={**body, "totals": {**body["totals"], "runs": runs}})

    answer(newer, 22)
    expect(total).to_have_text("22")
    answer(older, 11)
    ui_page.wait_for_timeout(500)
    expect(total).to_have_text("22")


def test_stats_compression_table_is_honest_when_nothing_is_counted(ui, ui_page):
    """A section that vanishes reads exactly like a section that says zero. With no
    counted run the heading stays and says what is missing."""
    ui.seed_run("uir", "20260715-100000", "finished", summary="ok")
    ui_page.goto(f"{ui.url}/#/stats")
    section = ui_page.locator(".stat-section", has=ui_page.get_by_role(
        "heading", name="Output compression by routine"))
    expect(section).to_contain_text("no counted run yet")


def test_stats_shows_the_prompt_cache_read_share(ui, ui_page):
    """A collapsed prompt-cache read share is invisible in every other column: the reads stay
    (the static prefix keeps hitting) and the token count FALLS. The headline card names both
    halves, and a per-slice column marks a share under half — reads alone would have shown
    this routine as healthy.
    """
    ui.seed_run("uir", "20260715-100000", "finished", summary="ok",
                usage={"in": 10, "out": 4, "cached_in": 900_000, "cache_write": 20_000})
    ui.seed_run("uir", "20260715-110000", "finished", summary="ok",
                usage={"in": 10, "out": 4, "cached_in": 10_000, "cache_write": 2_000_000})
    ui_page.goto(f"{ui.url}/#/stats")
    # headline card: the ratio, with both halves named so it is read rather than inferred
    card = ui_page.locator(".stat", has_text="prompt cache")
    expect(card).to_be_visible()
    expect(card).to_contain_text("31%")            # 910k read of 2.93M cache traffic
    expect(card).to_contain_text("written")
    # the per-slice column marks the degraded row
    section = ui_page.locator(".stat-section", has=ui_page.get_by_role(
        "heading", name="By routine / conversation"))
    expect(section.locator("tr", has_text="uir").locator("td.cache-low")).to_have_text("31%")


def test_stats_recipe_length_section(ui, ui_page):
    """F371: the Stats tab charts each routine's recipe length (instruction mass) as its
    own differently-colored bar, with a trend chip against the recipe as committed ~30
    days back in the routine's own git history."""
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


def test_cautions_table_shows_the_tallies_and_deletes_a_local_reminder(ui, ui_page):
    """The reminder and assist tallies had no surface at all for a release: engine-written JSON
    under state/, read by nothing a person opens. Reviewing whether a caution earns the turn it
    costs meant opening a file over ssh — and a local reminder, written by the run with no
    approval, could only be removed by editing that file by hand.
    """
    from rsched.core.paths import atomic_write_json
    from rsched.reminders import store

    d = ui.routine_dir("uir")
    (d / "state").mkdir(parents=True, exist_ok=True)
    seed_local_reminders(d, [store.Reminder(
        id="rem-mv", regex="^util:fs-ops mv ", description="it overwrites the destination",
        scope="local", created_run="r:1",
        stats={**store.blank_stats(), "fires": 3, "could_not": 2})], {})
    # the assist tally keeps the same stat fields a reminder's does (D239), and the row shows
    # the four outcome labels beside `fires` — a turn-costing hold with nothing but a count
    # cannot be reviewed for precision at all
    atomic_write_json(d / "state" / "assists.json",
                      {"git-checkpoint/before-the-first-repo-edit":
                       {"fires": 4, "could_not": 3, "would_have": 1, "did": 0, "didnt": 0}})

    ui_page.goto(f"{ui.url}/#/changes/uir")
    expect(ui_page.get_by_text("it overwrites the destination")).to_be_visible()
    key_cell = ui_page.locator('td[title="git-checkpoint/before-the-first-repo-edit"]')
    expect(key_cell).to_have_count(1)
    expect(key_cell).to_be_visible()
    assist_row = ui_page.locator("tr", has=key_cell)
    expect(assist_row).to_have_count(1)
    # fires, then could_not / would_have / did / didnt — an unlabelled column reads as a dash
    expect(assist_row.locator("td.num")).to_have_text(["4", "3", "1", "—", "—"])

    ui_page.get_by_role("button", name="delete").first.click()
    ui_page.get_by_role("button", name="delete", exact=True).last.click()
    expect(ui_page.get_by_text("it overwrites the destination")).to_have_count(0)
    assert store.load_local(d)[0] == []
