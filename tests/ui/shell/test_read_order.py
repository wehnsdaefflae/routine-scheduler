"""Only the newest read paints: an answer asked for before the reader acted, landing after what the
act showed, is dropped, whichever page or list it belongs to."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from ui_helpers import (
    bus_event,
    elapse,
    round_trip,
    seed_report,
    start_conversation,
    until,
    watch_requests,
)

QUESTIONS = re.compile("/api/questions$")


class _FirstRead:
    """The first request `matches(url)` accepts, kept back with the answer the server gave it THEN;
    every later one passes. `land()` hands the page that old answer."""

    def __init__(self, page, matches):
        self.page, self.matches, self.held = page, matches, []
        self.taken = False         # set before the fetch, during which a second read may come
        page.route(matches, self._handle)

    def _handle(self, route):
        if self.taken:
            route.continue_()
        else:
            self.taken = True
            self.held.append((route, route.fetch()))

    def __enter__(self):
        return self

    def asked(self, what: str) -> None:
        until(lambda: self.held, what=what, page=self.page)

    def land(self) -> None:
        route, stale = self.held.pop()
        route.fulfill(response=stale)
        route.request.response()
        round_trip(self.page)

    def __exit__(self, *_exc):
        if self.held:
            self.held[0][0].abort()


def test_a_slow_bus_reload_does_not_undo_a_pause(ui, ui_page):
    """The list read for a finished run says the routine is still active; the pause was pressed
    since."""
    ui_page.clock.install()
    ui_page.goto(f"{ui.url}/#/routines")
    pause = ui_page.locator("tr", has=ui_page.locator('a[href="#/routine/uir"]')).locator(
        'button[title^="pause this routine"]')
    resume = ui_page.locator('button[title^="resume this routine"]')
    expect(pause).to_be_visible()
    with _FirstRead(ui_page, lambda url: url.endswith("/api/routines")) as old:
        bus_event(ui_page, "run_finished", run_id="x", state="finished")
        ui_page.clock.run_for(3000)            # past the page's debounce
        old.asked("the bus reload's list read")
        pause.click()
        expect(resume).to_be_visible()
        old.land()
        expect(resume).to_be_visible()
        expect(ui_page.locator('button[title^="pause this routine"]')).to_have_count(0)


REPORT = {
    "schema": 1, "run_id": "self-audit:20260716-200000",
    "generated": "2026-07-16T20:00:00+00:00", "since": {"commit": "abc1234f", "window": "1 run"},
    "summary": "two items",
    "findings": [{"id": "F1", "severity": "problem", "title": "The thing is broken",
                  "detail": "x", "evidence": []}],
    "decisions": [{"id": "D1", "status": "open", "title": "Pick a path", "detail": "y",
                   "options": ["a", "b"]}],
}


def test_a_slow_filter_read_does_not_replace_the_one_you_chose(ui, ui_page, make_routine):
    """Two filters pressed one after the other: the first one's list arrives last."""
    make_routine(slug="self-audit")
    seed_report(ui.routines, REPORT)
    ui_page.goto(f"{ui.url}/#/messages?status=all&type=all")
    expect(ui_page.locator("#ref-F1")).to_be_visible()
    with _FirstRead(ui_page, lambda url: "/api/items?" in url and "type=finding" in url) as old:
        ui_page.locator(".filterbar .tag", has_text="findings").click()
        old.asked("the findings read")
        ui_page.locator(".filterbar .tag", has_text="decisions").click()
        expect(ui_page.locator("#ref-D1")).to_be_visible()
        expect(ui_page.locator("#ref-F1")).to_have_count(0)
        old.land()
        expect(ui_page.locator("#ref-D1")).to_be_visible()
        expect(ui_page.locator("#ref-F1")).to_have_count(0)


def test_a_slow_sidebar_read_does_not_bring_back_an_old_title(ui, ui_page):
    """The conversation list is read again on run events and after a rename; one begun before the
    rename holds the old title."""
    start_conversation(ui, ui_page, "Plan the trip.")
    row = ui_page.locator(".conv-item.on .conv-title")
    expect(row).to_contain_text("Plan the trip")
    with _FirstRead(ui_page, lambda url: url.endswith("/api/conversations")) as old:
        # said again until it is heard: the page listens once the conversation is on it
        until(lambda: old.held or bus_event(ui_page, "run_started", run_id="x"),
              what="the run event's list read", page=ui_page)
        title = ui_page.locator(".conv-h1")
        title.fill("Trip, renamed")
        title.evaluate("el => el.blur()")
        expect(row).to_have_text("Trip, renamed")
        old.land()
        expect(row).to_have_text("Trip, renamed")


def test_an_event_during_an_older_question_read_gets_a_read_of_its_own(ui, ui_page):
    """Every surface's refresh joins the one read in flight, but a read asked for BEFORE an event may
    not carry what the event announced: exactly one more follows it."""
    ui_page.clock.install()
    ui_page.goto(f"{ui.url}/#/help")
    ui_page.wait_for_selector("#view h1")
    ui_page.wait_for_load_state("networkidle")
    sent = watch_requests(ui_page, QUESTIONS)
    with _FirstRead(ui_page, QUESTIONS) as old:
        ui_page.evaluate("() => { import('/static/data/questions-store.js')"
                         ".then((m) => m.loadQuestions().catch(() => {})); }")
        old.asked("the explicit questions read")
        bus_event(ui_page, "run_state", state="waiting_user")
        old.land()
        elapse(ui_page, 4000)                  # past the store's window between two reads
    assert len(sent) == 2, f"the event was folded into a read that predates it: {sent}"
