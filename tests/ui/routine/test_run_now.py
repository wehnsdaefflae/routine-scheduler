"""Starting a run by hand: what the click sends, and that it sends it once."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from ui_helpers import held_requests, round_trip, until, visible_toast

RUN_POST = "**/api/routines/uir/run"
#: Where a run is started by hand: (the page, its button).
BUTTONS = {
    "the routine page": ("#/routine/uir", "[data-run-now]"),
    "its row on the Routines page": ("#/routines", 'button[title="run now"]'),
}


def test_run_now_takes_an_optional_brief(ui, ui_page):
    """The routine page's one message box doubles as Run now's brief: the run started by hand
    answers for its line instead of its recipe's Done when. Left empty, it is an ordinary run."""
    ui_page.goto(f"{ui.url}/#/routine/uir")
    brief = ui_page.locator('textarea[data-persist="nextrun-msg-uir"]')
    expect(brief).to_be_visible()
    brief.fill("check only the new grant call")
    with ui_page.expect_request(lambda r: r.method == "POST"
                                and r.url.endswith("/api/routines/uir/run")) as sent:
        ui_page.locator("[data-run-now]").click()
    assert sent.value.post_data_json == {"brief": "check only the new grant call"}
    until(lambda: ui.runner.fired == [("uir", "manual")], what="the manual fire")


@pytest.mark.parametrize("name", BUTTONS)
def test_a_double_click_starts_one_run_and_a_refusal_gives_the_button_back(ui, ui_page, name):
    """The button rests while its request is out, so the second press sends nothing. A refusal is
    said, and the button works again: a dead control would hide that the run never started."""
    address, button = BUTTONS[name]
    ui_page.goto(f"{ui.url}/{address}")
    start = ui_page.locator(button).first
    with held_requests(ui_page, RUN_POST) as held:
        start.dblclick()
        until(lambda: held, what="the run to be asked for", page=ui_page)
        expect(start).to_be_disabled()
        round_trip(ui_page)
        assert len(held) == 1, f"one double click asked for {len(held)} runs"
        held.pop().fulfill(status=409, json={"detail": "a run is already going"})
    expect(visible_toast(ui_page)).to_contain_text("a run is already going")
    expect(start).to_be_enabled()
    assert ui.runner.fired == []


def test_a_run_started_as_you_leave_the_routine_does_not_pull_you_to_it(ui, ui_page):
    """The page opens the run it started, but only for a reader who is still on it."""
    ui_page.goto(f"{ui.url}/#/routine/uir")
    with held_requests(ui_page, RUN_POST) as held:
        ui_page.locator("[data-run-now]").click()
        until(lambda: held, what="the run to be asked for", page=ui_page)
        ui_page.evaluate("location.hash = '#/help'")
        expect(ui_page.locator("#view h1")).to_have_text("Help")
    round_trip(ui_page)
    assert ui_page.url.endswith("#/help"), f"pulled to {ui_page.url}"
