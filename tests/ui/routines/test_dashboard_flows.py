"""The Routines page, end to end: the run-history strip, the running marker in both views, lane
membership and lane rows with their inline pause, a lane-managed schedule, the sortable table, and
a search that survives a live refresh. The view toggle and the lane controls ride the page's `⋯`
menu."""

from __future__ import annotations

import json

import yaml
from playwright.sync_api import expect

from ui_helpers import open_menu


def test_dashboard_heartbeat_strip(ui, ui_page):
    """The heartbeat strip answers 'is this routine RELIABLE, not just green today': one
    bar per recent run on the card AND the list view, outcome-bucketed (partial comes from
    status.json `outcome` — state alone reads finished), newest at the right edge, click
    opens that run."""
    ui.seed_run("uir", "20260710-070000", "finished", summary="ok run",
                usage={"in": 100, "out": 20, "cost": 0.02})
    partial_dir = ui.seed_run("uir", "20260711-070000", "finished", summary="stopped early",
                              usage={"in": 50, "out": 10})
    st = json.loads((partial_dir / "status.json").read_text(encoding="utf-8"))
    st["outcome"] = "partial"
    (partial_dir / "status.json").write_text(json.dumps(st), encoding="utf-8")
    ui.seed_run("uir", "20260712-070000", "failed", summary="boom")
    ui.seed_run("uir", "20260713-070000", "aborted")

    ui_page.goto(f"{ui.url}/#/routines")
    open_menu(ui_page)                 # the card view rides the page's ⋯ menu
    ui_page.get_by_role("button", name="▦ card view").click()   # list is the default (D72)
    card = ui_page.locator(".card", has_text="Test uir")
    strip = card.locator("svg.heartbeat")
    expect(strip).to_be_visible()
    for cls in ("hb-ok", "hb-partial", "hb-failed", "hb-aborted"):
        expect(strip.locator(f"rect.{cls}")).to_have_count(1)
    expect(strip.locator("rect.hb-empty")).to_have_count(11)   # 15 slots, 4 runs
    # newest run (the aborted one) sits at the right edge; its bar opens the run view
    strip.locator("a.hb-bar").last.click()
    expect(ui_page).to_have_url(f"{ui.url}/#/run/uir:20260713-070000")

    ui_page.goto(f"{ui.url}/#/routines")                                       # list view: same strip per row
    open_menu(ui_page)
    ui_page.get_by_role("button", name="☰ list view").click()
    row = ui_page.locator("table.list tbody tr", has_text="Test uir")
    expect(row.locator("svg.heartbeat")).to_be_visible()


def test_dashboard_running_marker_in_both_views(ui, ui_page):
    """A routine with a run in flight is visually marked as running in BOTH the card view
    (.card.live — the mint left-edge) AND the list view (tr.live). The list view used to
    omit the marker entirely: its row only ever got the `attention` class (waiting on a
    question), never `live`, so a running routine looked idle in the table."""
    ui.seed_run("uir", "20260714-070000", "running")

    ui_page.goto(f"{ui.url}/#/routines")
    open_menu(ui_page)                 # the card view rides the page's ⋯ menu
    ui_page.get_by_role("button", name="▦ card view").click()   # list is the default (D72)
    expect(ui_page.locator(".card.live", has_text="Test uir")).to_be_visible()

    open_menu(ui_page)
    ui_page.get_by_role("button", name="☰ list view").click()
    expect(ui_page.locator("table.list tbody tr.live", has_text="Test uir")).to_be_visible()


def test_dashboard_shows_lane_membership(ui, ui_page):
    """R107/F269: a routine's lane membership is visible on the Routines list — a lane
    chip on the card AND in the list-view row — so lanes are discoverable from the routines
    page. Clicking the chip opens the lane's editor in place (D80: this page IS the
    lane-management surface — there is no separate lanes subpage)."""
    from rsched.fleet import lanes

    rec = lanes.create(ui.routines, name="Maintenance",
                       members=[{"slug": "uir"}], on_failure="stop")

    ui_page.goto(f"{ui.url}/#/routines")
    open_menu(ui_page)                 # the card view rides the page's ⋯ menu
    ui_page.get_by_role("button", name="▦ card view").click()   # list is the default (D72)
    card = ui_page.locator(".card", has_text="Test uir")
    chip = card.locator("button.lane-chip", has_text="Maintenance")
    expect(chip).to_be_visible()
    chip.click()
    expect(ui_page.locator(f'[data-lane="{rec["id"]}"]')).to_be_visible()
    ui_page.locator("[data-lane-editor-close]").click()

    # list view: a routine in a lane lives ONLY under its lane row (F281) — expand it,
    # then the member row carries the same chip
    ui_page.goto(f"{ui.url}/#/routines")
    open_menu(ui_page)
    ui_page.get_by_role("button", name="☰ list view").click()
    expect(ui_page.locator("table.list tbody tr", has_text="Test uir")).to_have_count(0)
    ui_page.locator("tr.lane-row", has_text="Maintenance").get_by_text("⛓ Maintenance").click()
    row = ui_page.locator("tr.lane-member", has_text="Test uir")
    expect(row.locator("button.lane-chip", has_text="Maintenance")).to_be_visible()


def test_dashboard_list_default_lane_rows_and_inline_pause(ui, ui_page):
    """D72+D73 (operator-selected 2026-08-05): the TABLE is the default routines view (the
    five compressed columns fit the normal shell column — the full-width breakout is
    retired); a lane is a collapsible row whose expansion lists its members; and every row
    carries an inline ⏸ pause / ▷ resume that PATCHes `enabled` without a trip to the
    config page."""
    from rsched.fleet import lanes

    lanes.create(ui.routines, name="Nightly", members=[{"slug": "uir"}],
                 on_failure="stop")

    ui_page.goto(f"{ui.url}/#/routines")
    expect(ui_page.locator("table.list")).to_be_visible()   # no toggle click — the default

    # the lane row: present, collapsed by default, expands to member rows, collapses back.
    # F281 (reviewer order 2026-08-06): a routine in a lane appears ONLY under its lane row —
    # collapsed means NO row for it anywhere, expanded means exactly one member row.
    # (D80 put the management buttons on the row, so the toggle clicks target the label.)
    lrow = ui_page.locator("tr.lane-row", has_text="Nightly")
    expect(lrow).to_be_visible()
    expect(ui_page.locator("tr.lane-member")).to_have_count(0)
    expect(ui_page.locator("table.list tbody tr", has_text="Test uir")).to_have_count(0)
    lrow.get_by_text("⛓ Nightly").click()
    expect(ui_page.locator("tr.lane-member", has_text="Test uir")).to_be_visible()
    expect(ui_page.locator("table.list tbody tr", has_text="Test uir")).to_have_count(1)
    ui_page.locator("tr.lane-row", has_text="Nightly").get_by_text("⛓ Nightly").click()
    expect(ui_page.locator("tr.lane-member")).to_have_count(0)

    # inline pause on the expanded MEMBER row (the only row a lane's routine has, F281):
    # the row controls are icon-only (⏸ pause / hollow ▷ resume — action text in the hover
    # title); pausing disables the routine on disk, dims the row, and re-renders…
    ui_page.locator("tr.lane-row", has_text="Nightly").get_by_text("⛓ Nightly").click()
    ui_page.locator("table.list tbody tr", has_text="Test uir").last \
        .get_by_role("button", name="⏸").click()
    row = ui_page.locator("table.list tbody tr.disabled-row", has_text="Test uir")
    expect(row).to_be_visible()          # the dimmed row…
    expect(row.locator("td").nth(1)).to_have_text("Off")   # …and says so where WHEN was
    cfg = yaml.safe_load((ui.routines / "uir" / "routine.yaml").read_text(encoding="utf-8"))
    # The inline control PATCHes `enabled`, and that is where it lands: the one off switch
    # every reader reads, with no second spelling written into the schedule beside it.
    assert cfg["enabled"] is False
    assert "disabled" not in cfg["schedule"]
    # …and resumes from the same control
    ui_page.locator("table.list tbody tr", has_text="Test uir").last \
        .get_by_role("button", name="▷").click()
    expect(ui_page.locator("table.list tbody tr", has_text="Test uir").last
           .get_by_role("button", name="⏸")).to_be_visible()


def test_dashboard_lane_managed_schedule_shown(ui, ui_page):
    """R313: a member of a SCHEDULED lane must not render its vestigial own cron — the
    daemon suppresses it, so the row shows the lane's schedule (⛓ name — sentence) and
    the lane header row carries the same sentence."""
    from rsched.fleet import lanes

    # the member keeps a vestigial cron of its own — exactly the lying state R313 reported
    cfg_path = ui.routines / "uir" / "routine.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    cfg["cron"] = "0 11 * * *"
    cfg_path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    lanes.create(ui.routines, name="Sched", members=[{"slug": "uir"}],
                 on_failure="stop", cron="0 10 * * *", tz="Europe/Berlin")

    ui_page.goto(f"{ui.url}/#/routines")
    lrow = ui_page.locator("tr.lane-row", has_text="Sched")
    expect(lrow).to_contain_text("Every day at 10:00")     # header names the lane cron
    lrow.get_by_text("⛓ Sched").click()                    # expand the member row
    # the Next cell (routine · next · last run · history · controls): WHEN it fires, with the
    # lane's sentence on the hover — never the vestigial own cron
    cell = ui_page.locator("tr.lane-member", has_text="Test uir").locator("td").nth(1)
    expect(cell.locator("span").first).to_have_attribute("title", "⛓ Sched — Every day at 10:00")
    expect(cell).not_to_contain_text("11:00")              # the vestigial cron is gone


def test_dashboard_table_sort_reverses_on_reclick(ui, ui_page):
    """F208: clicking a sortable column header sorts by it; re-clicking the ACTIVE column
    reverses the direction (was a no-op) — the header arrow shows ▴ asc / ▾ desc."""
    ui.seed_run("uir", "20260729-070000", "finished", summary="ok")
    ui_page.goto(f"{ui.url}/#/routines")            # the table IS the default view (D72)
    routine_th = ui_page.locator("table.list th", has_text="routine")
    routine_th.click()                                   # name column, natural ascending
    expect(routine_th).to_contain_text("▴")
    routine_th.click()                                   # re-click → reverse to descending
    expect(routine_th).to_contain_text("▾")
    routine_th.click()                                   # and back to ascending
    expect(routine_th).to_contain_text("▴")


def test_dashboard_live_refresh_preserves_search_focus(ui, ui_page):
    """F229: while ≥1 routine runs, live bus events refresh the dashboard ~every 600ms. The
    refresh must NOT tear down the search box — doing so destroyed a user's focus and
    half-typed search text, the 'UI non-responsive with >1 routine running' symptom. Typing
    survives a live refresh."""
    ui.seed_run("uir", "20260729-070000", "finished", summary="ok")
    ui_page.goto(f"{ui.url}/#/routines")
    search = ui_page.locator("input.find[type=search]")
    expect(search).to_be_visible()
    search.click()
    search.type("uir")
    # a live bus event (as app.js dispatches from /api/events) with the tag set UNCHANGED
    ui_page.evaluate(
        "window.dispatchEvent(new CustomEvent('rsched-bus', {detail: {event: 'run_started'}}))")
    ui_page.wait_for_timeout(900)   # past the 600ms dashboard debounce
    # the SAME input node still holds focus and the typed text — not a fresh replaced node
    expect(search).to_be_focused()
    expect(search).to_have_value("uir")
