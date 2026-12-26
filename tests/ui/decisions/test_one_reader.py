"""The list of open decisions has ONE reader (data/questions-store.js): however many surfaces show
it, a bus event costs one request, and an event that cannot change a decision costs none."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from ui_helpers import bus_event, round_trip, watch_requests

LIST = re.compile(r"/api/questions(\?settled=\d+)?$")


def _three_surfaces(ui, page):
    """The Messages page with its activity feed open, whose tile, the rail's badge and a run's
    notifier all read the list; returns the tile's number."""
    ui.seed_run("uir", "20260714-070000", "finished")
    ui.seed_question("uir", "q-first", "Which colour?", asked="20260714-070000")
    page.goto(f"{ui.url}/#/messages")
    page.locator(".activity-panel > summary").click()
    count = page.locator(".activity-panel .stat", has=page.locator(
        ".l", has_text="open decisions")).locator(".v")
    expect(count).to_have_text("1")
    expect(page.locator("#q-badge")).to_have_text("1")
    return count


def test_two_surfaces_that_show_the_decisions_are_fed_by_one_read(ui, ui_page):
    """Both surfaces move to the new count on a single request: a reader of its own per surface
    would multiply every bus event by the number of them on screen."""
    count = _three_surfaces(ui, ui_page)
    ui.seed_question("uir", "q-second", "Which font?", asked="20260714-080000")
    reads = watch_requests(ui_page, LIST)
    bus_event(ui_page, "run_state", run_id="uir:20260714-070000")
    expect(count).to_have_text("2")
    expect(ui_page.locator("#q-badge")).to_have_text("2")
    round_trip(ui_page)
    assert len(reads) == 1, reads


def test_an_event_that_cannot_touch_a_decision_reads_nothing(ui, ui_page):
    """The model-call events arrive several times a second while a run works, so a list read on
    each of them would be the console's busiest request."""
    _three_surfaces(ui, ui_page)
    reads = watch_requests(ui_page, LIST)
    for event in ("llm_task", "llm_process"):
        bus_event(ui_page, event)
    round_trip(ui_page)
    assert reads == []
