"""The corner view of the machine: there for every routine with a screen, whatever the machine is
doing, on the screen the operator chose, and never holding the machine awake."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from machine_builders import ALPHA, BETA, console_world, until
from machine_console import STATE, poll, use_machine
from screens import DOCK_FOLDED, DOCK_OPEN, MACHINE, answering, dials
from ui_helpers import round_trip


@pytest.fixture
def world(monkeypatch):
    with console_world(monkeypatch) as found:
        yield found


@pytest.fixture
def dock(ui_page):
    ui_page.set_viewport_size(DOCK_OPEN)
    return ui_page.locator("#machine-dock")


def test_no_screen_no_dock(ui, ui_page, dock):
    """A routine that only runs its commands in the machine has a page, and nothing to preview."""
    use_machine(ui, "alpha", screen=False, isolation="vm")
    with ui_page.expect_response(STATE):
        ui_page.goto(f"{ui.url}/#/routines")
    expect(ui_page.locator("#nav-machine")).to_be_visible()
    round_trip(ui_page)
    expect(dock).to_be_hidden()


def test_a_broker_nobody_can_ask_reads_unknown_even_folded(ui, ui_page, dock):
    use_machine(ui, "alpha")
    ui_page.set_viewport_size(DOCK_FOLDED)
    ui_page.goto(f"{ui.url}/#/routines")
    expect(dock).to_contain_text("unknown")
    dock.get_by_role("button", name="show").click()
    expect(dock.locator(".sd-note")).to_contain_text("The machine's state is unknown")


def test_a_console_that_cannot_ask_at_all_reads_unknown(ui, ui_page, dock):
    ui_page.route("**/api/machine", lambda r: r.fulfill(status=500, json={"detail": "away"}))
    ui_page.goto(f"{ui.url}/#/routines")
    expect(dock).to_contain_text("unknown")


def test_every_routine_with_a_screen_is_offered_and_the_choice_holds(ui, ui_page, dock, world):
    """The working one leads; the suspended ones are there too, with words in place of a picture."""
    for slug in ("alpha", "beta"):
        use_machine(ui, slug)
    use_machine(ui, "chat", home="conversations")
    beta = world.run(BETA, screen=True)
    beta.next()
    answering(ui_page, MACHINE)
    sockets = dials(ui_page, MACHINE)
    ui_page.goto(f"{ui.url}/#/routines")
    pick = dock.get_by_label("screen to preview")
    expect(pick.locator("option")).to_have_text(["beta · working", "alpha", "chat · conversation"])
    frame = dock.locator("iframe.sd-frame")
    expect(frame).to_have_attribute("src", re.compile(r"websockify%3Ftoken%3D.*view_only=1"))
    assert "lease" not in frame.get_attribute("src")

    pick.select_option("routines/alpha")
    expect(dock.locator(".sd-note")).to_contain_text("alpha has no screen open right now")
    poll(ui_page)
    ui_page.reload()
    expect(pick).to_have_value("routines/alpha")

    beta.close()
    until(lambda: not world.machine.leases, "the run's end")
    world.suspend()
    poll(ui_page)
    expect(dock).to_contain_text("suspended")
    expect(dock.locator(".sd-note")).to_contain_text("Opening the screen wakes it")
    expect(dock.locator("iframe")).to_have_count(0)
    assert all("token=" in url for url in sockets)
    assert not world.machine.leases, "looking held the machine"


def test_a_failed_read_keeps_the_picture(ui, ui_page, dock, world):
    use_machine(ui, "alpha")
    world.run(ALPHA, screen=True).next()
    answering(ui_page, MACHINE)
    ui_page.goto(f"{ui.url}/#/routines")
    frame = dock.locator("iframe.sd-frame")
    expect(frame).to_be_visible()
    frame.evaluate("(f) => { f.sameFrame = true; }")
    ui_page.route("**/api/machine", lambda r: r.fulfill(status=500, json={"detail": "away"}))
    poll(ui_page)
    expect(dock).to_contain_text("unknown")
    assert frame.evaluate("(f) => f.sameFrame === true"), "a failed read rebuilt the frame"


def test_the_dock_steps_aside_on_the_machines_own_page(ui, ui_page, dock, world):
    use_machine(ui, "alpha")
    ui_page.goto(f"{ui.url}/#/routines")
    dock.get_by_role("link", name="Machine").click()
    expect(ui_page).to_have_url(re.compile(r"#/machine$"))
    expect(dock).to_be_hidden()
