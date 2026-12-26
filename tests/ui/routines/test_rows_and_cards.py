"""The Routines page, end to end: the run-history strip, the running marker in both views, lane
membership and lane rows with their inline pause, a lane-managed schedule, the sortable table, and
a search that survives a live refresh. The view toggle and the lane controls ride the page's `⋯`
menu."""

from __future__ import annotations

import json
import re

import yaml
from playwright.sync_api import expect

from ui_helpers import bus_event, open_menu, round_trip


def test_the_heartbeat_strip_shows_how_each_recent_run_ended(ui, ui_page):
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
    ui_page.get_by_role("button", name="▦ card view").click()   # list is the default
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


def test_a_running_routine_is_marked_in_the_cards_and_in_the_table(ui, ui_page):
    """A routine with a run in flight is marked as running in the card view AND in the table, where
    it would otherwise look idle."""
    ui.seed_run("uir", "20260714-070000", "running")

    ui_page.goto(f"{ui.url}/#/routines")
    open_menu(ui_page)                 # the card view rides the page's ⋯ menu
    ui_page.get_by_role("button", name="▦ card view").click()   # list is the default
    expect(ui_page.locator(".card.live", has_text="Test uir")).to_be_visible()

    open_menu(ui_page)
    ui_page.get_by_role("button", name="☰ list view").click()
    expect(ui_page.locator("table.list tbody tr.live", has_text="Test uir")).to_be_visible()


def test_a_lane_is_a_chip_that_opens_its_editor(ui, ui_page):
    """A lane is found from the page its members are on: a chip on the card and on the table's row,
    whose click opens the lane's editor in place."""
    from rsched.fleet import lanes

    rec = lanes.create(ui.routines, name="Maintenance",
                       members=[{"slug": "uir"}], on_failure="stop")

    ui_page.goto(f"{ui.url}/#/routines")
    open_menu(ui_page)                 # the card view rides the page's ⋯ menu
    ui_page.get_by_role("button", name="▦ card view").click()   # list is the default
    card = ui_page.locator(".card", has_text="Test uir")
    chip = card.locator("button.lane-chip", has_text="Maintenance")
    expect(chip).to_be_visible()
    chip.click()
    expect(ui_page.locator(f'[data-lane="{rec["id"]}"]')).to_be_visible()
    ui_page.locator("[data-lane-editor-close]").click()

    # list view: a routine in a lane lives ONLY under its lane row — expand it,
    # then the member row carries the same chip
    ui_page.goto(f"{ui.url}/#/routines")
    open_menu(ui_page)
    ui_page.get_by_role("button", name="☰ list view").click()
    expect(ui_page.locator("table.list tbody tr", has_text="Test uir")).to_have_count(0)
    ui_page.locator("tr.lane-row", has_text="Maintenance").get_by_text("⛓ Maintenance").click()
    row = ui_page.locator("tr.lane-member", has_text="Test uir")
    expect(row.locator("button.lane-chip", has_text="Maintenance")).to_be_visible()


def test_the_page_opens_on_a_table_whose_rows_unfold_and_pause(ui, ui_page):
    """The page opens on the table; a lane is one row that unfolds to its members, and each row
    pauses or resumes its routine without a trip to its settings."""
    from rsched.fleet import lanes

    lanes.create(ui.routines, name="Nightly", members=[{"slug": "uir"}],
                 on_failure="stop")

    ui_page.goto(f"{ui.url}/#/routines")
    expect(ui_page.locator("table.list")).to_be_visible()   # no toggle click — the default

    # the lane row: present, collapsed by default, expands to member rows, collapses back.
    # a routine in a lane appears ONLY under its lane row —
    # collapsed means NO row for it anywhere, expanded means exactly one member row.
    # (The row carries buttons too, so the toggle clicks target the label.)
    lrow = ui_page.locator("tr.lane-row", has_text="Nightly")
    expect(lrow).to_be_visible()
    expect(ui_page.locator("tr.lane-member")).to_have_count(0)
    expect(ui_page.locator("table.list tbody tr", has_text="Test uir")).to_have_count(0)
    lrow.get_by_text("⛓ Nightly").click()
    expect(ui_page.locator("tr.lane-member", has_text="Test uir")).to_be_visible()
    expect(ui_page.locator("table.list tbody tr", has_text="Test uir")).to_have_count(1)
    ui_page.locator("tr.lane-row", has_text="Nightly").get_by_text("⛓ Nightly").click()
    expect(ui_page.locator("tr.lane-member")).to_have_count(0)

    # inline pause on the expanded MEMBER row (the only row a lane's routine has):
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


def test_a_lane_members_row_shows_the_lanes_schedule(ui, ui_page):
    """The daemon suppresses the cron of a routine in a scheduled lane, so its row shows the lane's
    schedule and never its own (R313)."""
    from rsched.fleet import lanes

    # the member keeps a vestigial cron of its own, which must not show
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


def test_a_redraw_leaves_the_search_box_its_text_and_focus(ui, ui_page):
    """While a routine runs, the page redraws several times a minute: the search box keeps its text
    and the focus through it (F229)."""
    ui.seed_run("uir", "20260729-070000", "finished", summary="ok")
    ui_page.goto(f"{ui.url}/#/routines")
    search = ui_page.locator("input.find[type=search]")
    expect(search).to_be_visible()
    search.click()
    search.type("uir")
    # a live bus event (as app.js dispatches from /api/events) with the tag set UNCHANGED
    with ui_page.expect_response(re.compile(r"/api/routines$")):
        bus_event(ui_page, "run_started")
    round_trip(ui_page)
    # the SAME input node still holds focus and the typed text — not a fresh replaced node
    expect(search).to_be_focused()
    expect(search).to_have_value("uir")
