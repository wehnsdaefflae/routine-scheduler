"""Asking a live run for a supervisor's rung from its page."""

from __future__ import annotations

import json

from playwright.sync_api import expect

from ui_helpers import RUN_MENU, held_requests, open_menu, until


def test_run_view_supervise_button_asks_a_live_run_for_a_rung(ui, ui_page):
    """A routine runs once at a time, so supervising a run in flight is a request ON that run,
    honoured at its next turn boundary: the live page offers it, an ended one does not (F750)."""
    ui.seed_run("uis", "20260716-080000", "running")

    posted = {}

    def handle(route):
        posted["hit"] = True
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps({"ok": True,
                                       "supervise": "a rung runs at this run's next "
                                                    "turn boundary"}))
    ui_page.route("**/api/runs/uis:20260716-080000/supervise", handle)

    ui_page.goto(f"{ui.url}/#/run/uis:20260716-080000")
    supervise = ui_page.get_by_role("button", name="👁 supervise")
    expect(supervise).to_be_visible()                      # live run → the control is offered
    expect(ui_page.get_by_role("button", name="⟲ rewind")).to_be_hidden()   # …and rewind is not
    supervise.click()
    # The POST is the contract, as for ⟲ rewind: the success toast is transient and asserting
    # its visibility races its own timeout.
    until(lambda: posted, what="the request for a rung", page=ui_page)


def test_supervise_is_dead_while_in_flight_and_hands_focus_back_after(ui, ui_page):
    """The button rests while its request is out, and gives the keyboard its place back afterwards."""
    ui.seed_run("uithrow", "20260716-081500", "running")
    with held_requests(ui_page, "**/api/runs/uithrow:20260716-081500/supervise") as held:
        ui_page.goto(f"{ui.url}/#/run/uithrow:20260716-081500")
        supervise = ui_page.get_by_role("button", name="👁 supervise")
        expect(supervise).to_be_visible()
        supervise.focus()
        supervise.click()
        expect(supervise).to_be_disabled()          # in flight: the ask cannot be sent twice
        until(lambda: held, what="the request for a rung", page=ui_page)

        held.pop().fulfill(json={"ok": True, "supervise": "a rung runs next boundary"})
    expect(supervise).to_be_enabled()           # the `finally` re-enable
    expect(supervise).to_be_focused()           # …and the focus `act` hands back


def test_a_terminal_run_offers_rewind_and_not_supervise(ui, ui_page):
    """An ended run has no turn boundary left to supervise at, and rewind is the remedy that is
    left."""
    ui.seed_run("uit", "20260716-090000", "failed", summary="died on overflow")

    ui_page.goto(f"{ui.url}/#/run/uit:20260716-090000")
    open_menu(ui_page, RUN_MENU)       # rewind and undo ride the run's ⋯ menu
    expect(ui_page.get_by_role("button", name="⟲ rewind")).to_be_visible()
    expect(ui_page.get_by_role("button", name="👁 supervise")).to_be_hidden()
