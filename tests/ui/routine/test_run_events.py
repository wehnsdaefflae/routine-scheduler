"""What the routine page reads again when a run starts or ends, and which of two answers it keeps."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from ui_helpers import bus_event, held_requests, round_trip, until, watch_requests

RUN = "uir:20260714-070000"
OF_THIS_ROUTINE = re.compile(r"/api/routines/uir(/|$)")
DETAIL = re.compile(r"/api/routines/uir$")


def _open(ui, page) -> list[str]:
    """The page once its own first reads have ended; returns the list its later ones land in."""
    out: list = []
    page.on("request", lambda r: out.append(r) if OF_THIS_ROUTINE.search(r.url) else None)
    for over in ("requestfinished", "requestfailed"):
        page.on(over, lambda r: out.remove(r) if r in out else None)
    page.goto(f"{ui.url}/#/routine/uir")
    page.wait_for_selector("[data-run-now]")
    page.wait_for_selector(".rgroup-head", state="attached")
    until(lambda: not out, what="the end of the page's first reads", page=page)
    round_trip(page)
    return watch_requests(page, OF_THIS_ROUTINE)


#: event -> (whose run, what of this routine it is read again for)
EVENTS = {
    "its own run starts": ("run_started", RUN, {"", "messages"}),
    "its own run ends": ("run_finished", RUN,
                         {"", "messages", "surface", "settings", "finish-line", "claim-screen"}),
    "another routine's run ends": ("run_finished", "uir2:20260714-070000", set()),
    "a question elsewhere": ("run_state", RUN, set()),
}


@pytest.mark.parametrize("name", EVENTS)
def test_a_run_event_reads_only_what_it_can_have_changed(ui, ui_page, name):
    """A run's start moves the status and drains the inbox; only its end can close a setup row,
    land what it proposed, report on the finish line or add a pair to the claim screen's
    measurement; and another routine's run moves nothing here. Each reads the routine's detail once
    at most."""
    event, run_id, wanted = EVENTS[name]
    read = _open(ui, ui_page)
    bus_event(ui_page, event, run_id=run_id)
    until(lambda: {_part(u) for u in read} >= wanted, what=f"the reads of {wanted}", page=ui_page)
    round_trip(ui_page)
    assert len([u for u in read if DETAIL.search(u)]) == (1 if wanted else 0), read
    assert {_part(u) for u in read} == wanted, read


def _part(url: str) -> str:
    """Which part of the routine a read is for: "" is its detail."""
    return url.split("?", maxsplit=1)[0].partition("/api/routines/uir")[2].strip("/")


def test_a_run_ending_during_an_older_read_keeps_the_newer_list(ui, ui_page):
    """Two runs end close together, and the detail read for the first answers last: it knows
    nothing of the second, so painting it would take that run off the page."""
    ui.seed_run("uir", "20260714-070000", "finished", summary="the first")
    _open(ui, ui_page)
    rows = ui_page.locator(".runs-box")
    expect(rows).to_contain_text("the first")
    with held_requests(ui_page, DETAIL) as held:
        bus_event(ui_page, "run_finished", run_id=RUN, state="finished")
        until(lambda: held, what="the read for the first", page=ui_page)
        older = held.pop()
        stale = older.fetch()
        ui.seed_run("uir", "20260715-070000", "finished", summary="the second")
        bus_event(ui_page, "run_finished", run_id="uir:20260715-070000", state="finished")
        until(lambda: held, what="the read for the second", page=ui_page)
        held.pop().continue_()
        expect(rows).to_contain_text("the second")
        older.fulfill(response=stale)
        older.request.response()
    round_trip(ui_page)
    expect(rows).to_contain_text("the second")
