"""D259 item 1 in the browser: the run rail's DELIVERABLES card, the surface a person actually
reads. The collection itself is pinned in tests/engine/finish/test_deliverables.py; these are the claims only
a loaded page can settle — a finished run that produced files shows one row per file with its
size, a row written outside the routine's own folder says so where it is read, a run that
produced nothing gains NO rail caption (tests/ui/routine/settings/test_finish_line.py pins the caption list), and
the card's opener addresses the run's own file route.
"""

from __future__ import annotations

import re

from playwright.sync_api import expect

#: What the engine's collector records, as status.json carries it.
ROWS = [{"path": "artifacts/report.md", "size": 2048, "kind": "artifact"},
        {"path": "artifacts/from-sub-1/handed.md", "size": 120, "kind": "handback"},
        {"path": "/srv/elsewhere/leaked.md", "size": 12, "kind": "outside"}]


def _seed_with_deliverables(ui, ts: str, state: str = "finished", rows=None):
    """A run whose status.json carries a collected list — `seed_run` writes the rest."""
    from rsched.core.paths import atomic_write_json, read_json

    run = ui.seed_run("uir", ts, state, summary="done")
    status = read_json(run / "status.json")
    status["deliverables"] = ROWS if rows is None else rows
    atomic_write_json(run / "status.json", status)
    return run


def test_a_finished_run_shows_every_file_it_produced_as_a_row(ui, ui_page):
    ts = "20260908-100000"
    _seed_with_deliverables(ui, ts)

    ui_page.set_viewport_size({"width": 1425, "height": 900})
    ui_page.goto(f"{ui.url}/#/run/uir:{ts}")

    card = ui_page.locator("[data-deliverables]")
    expect(card).to_have_count(1)
    expect(card).to_be_visible()
    rows = card.locator(".dlv-row")
    expect(rows).to_have_count(len(ROWS))
    assert card.get_attribute("data-deliverables") == str(len(ROWS))
    expect(card).to_contain_text("artifacts/report.md")
    expect(card).to_contain_text("2.0 KB")
    # how a file was made rides its row's tooltip; only a WARNING is said on the row itself
    expect(card.locator('[data-dlv-kind="handback"]')).to_have_attribute(
        "title", re.compile("handed back by a child run"))
    expect(card.locator('[data-dlv-kind="handback"]')).not_to_contain_text("handed back")
    # and it is a foldable rail section like every other, leading the rail
    expect(ui_page.locator('.run-rail .rail-cap[data-rail="deliverables"]')).to_be_visible()
    first = ui_page.locator(".run-rail .rail-cap").first
    expect(first).to_have_attribute("data-rail", "deliverables")


def test_a_file_written_outside_the_routines_folder_says_so_on_the_page(ui, ui_page):
    """The operator's clause, where it is read: the row is PRESENT, carries the engine's kind
    and wears the warning tone rather than SUMMONS — nothing is waiting on a person."""
    ts = "20260908-110000"
    _seed_with_deliverables(ui, ts)

    ui_page.set_viewport_size({"width": 1425, "height": 900})
    ui_page.goto(f"{ui.url}/#/run/uir:{ts}")

    outside = ui_page.locator('[data-deliverables] .dlv-row[data-dlv-kind="outside"]')
    expect(outside).to_have_count(1)
    expect(outside).to_be_visible()
    expect(outside).to_contain_text("written outside its own folder")
    expect(outside).to_have_class(re.compile(r"\bdlv-outside\b"))


def test_a_run_that_produced_nothing_gains_no_deliverables_caption(ui, ui_page):
    """The absent-card half: a run whose status carries no list gets no caption at all, which
    is what keeps the pinned rail caption list true for every ordinary run."""
    ts = "20260908-120000"
    ui.seed_run("uir", ts, "finished", summary="nothing was due")

    ui_page.set_viewport_size({"width": 1425, "height": 900})
    ui_page.goto(f"{ui.url}/#/run/uir:{ts}")

    expect(ui_page.locator(".run-rail .rail-cap").first).to_be_visible()
    expect(ui_page.locator("[data-deliverables]")).to_have_count(0)
    expect(ui_page.locator('.run-rail .rail-cap[data-rail="deliverables"]')).to_have_count(0)


def test_a_rows_opener_asks_the_runs_own_file_route_for_that_path(ui, ui_page):
    """A deliverable is fetched WITH the auth header from the run's file route and handed to the
    browser from a blob URL — an <a href> cannot carry Authorization. The claim is the REQUEST
    the click makes, which is what makes the link a working link rather than a label."""
    ts = "20260908-130000"
    _seed_with_deliverables(ui, ts, rows=[ROWS[0]])

    ui_page.set_viewport_size({"width": 1425, "height": 900})
    ui_page.goto(f"{ui.url}/#/run/uir:{ts}")

    opener = ui_page.locator("[data-deliverables] .dlv-open")
    expect(opener).to_have_count(1)
    with ui_page.expect_request(
            lambda r: "/api/runs/uir:" in r.url and "/file?path=" in r.url) as sent:
        opener.click()
    assert "artifacts%2Freport.md" in sent.value.url
