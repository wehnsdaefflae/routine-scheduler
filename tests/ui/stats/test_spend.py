"""What runs cost, on the Routines page and on Stats."""

from __future__ import annotations

import json

from playwright.sync_api import expect

from helpers import write_usage_stream
from ui_helpers import (
    open_menu,
)


def test_spend_surfaces(ui, ui_page):
    entries = [
        {"ts": "2026-06-10T08:00:00+00:00", "routine": "uir", "depth": 0,
         "tokens": 900_000, "volume": 900_000, "notional_cost": 0.9, "cost": 0.0},
        {"ts": "2026-07-10T08:00:00+00:00", "routine": "uir", "depth": 0,
         "tokens": 2_000_000, "volume": 2_000_000, "notional_cost": 2.0, "cost": 0.0},
    ]
    ctrl = ui.routines / ".control"
    ctrl.mkdir(parents=True, exist_ok=True)
    (ctrl / "workflow-usage.jsonl").write_text(
        "".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")
    ui.seed_run("uir", "20260714-070000", "finished", summary="ran",
                usage={"in": 10, "out": 5, "cost": 0.01})

    ui_page.goto(f"{ui.url}/#/routines")   # dashboard: the card carries the compact month line
    open_menu(ui_page)                 # the card view rides the page's ⋯ menu
    ui_page.get_by_role("button", name="▦ card view").click()   # list is the default
    card = ui_page.locator(".card", has_text="Test uir")
    expect(card).to_contain_text("Jul: 2.00M vol")
    expect(card).to_contain_text("Jun: 900.0k vol")
    expect(card.locator(".chip.partial", has_text="growing")).to_be_visible()

    ui_page.goto(f"{ui.url}/#/stats")   # stats: the monthly table with the trend chip
    section = ui_page.locator(".stat-section", has_text="Monthly spend by routine")
    expect(section).to_be_visible()
    row = section.locator("tbody tr", has_text="uir")
    expect(row).to_contain_text("2.00M · $2.00")
    expect(row.locator(".chip.partial", has_text="growing")).to_be_visible()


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
