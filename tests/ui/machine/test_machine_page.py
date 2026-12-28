"""The Machine page: what the machine is doing and for whom, a screen opened, kept and ended, and a
power-off that names everybody it hits."""

from __future__ import annotations

import re

import pytest
import yaml
from playwright.sync_api import expect

from machine_builders import ALPHA, BETA, console_world, until
from machine_console import poll, use_machine
from ui_helpers import confirm_modal, round_trip, visible_toast
from viewports import PHONE


@pytest.fixture
def world(monkeypatch):
    with console_world(monkeypatch) as found:
        yield found


def _card(page, user: str = "routines/alpha"):
    return page.locator(f'[data-machine-user="{user}"]')


def test_without_a_broker_the_page_says_unknown_and_still_names_who_uses_it(ui, ui_page):
    use_machine(ui, "alpha")
    ui_page.goto(f"{ui.url}/#/machine")
    status = ui_page.locator("[data-machine-status]")
    expect(status.locator(".chip")).to_have_text("unknown")
    expect(status).to_contain_text("it is not running on this host")
    expect(status.get_by_role("button", name="power off")).to_be_disabled()
    expect(status).not_to_contain_text("nobody")
    expect(_card(ui_page)).to_contain_text("The machine's state is unknown")


def test_nobody_uses_it(ui, ui_page, world):
    ui_page.goto(f"{ui.url}/#/machine")
    expect(ui_page.locator("#view")).to_contain_text("No routine uses the machine")
    expect(ui_page.locator("[data-machine-status] .chip")).to_have_text("off")
    expect(ui_page.locator("#nav-machine")).to_be_hidden()
    ui_page.get_by_role("link", name="what it may reach").click()
    expect(ui_page.locator("#view h1")).to_have_text("What the machine may reach")


def test_a_suspended_machine_says_so_for_every_screen(ui, ui_page, world):
    use_machine(ui, "alpha")
    lease = world.run(ALPHA)
    lease.next()
    lease.close()
    world.suspend()
    ui_page.goto(f"{ui.url}/#/machine")
    expect(ui_page.locator("[data-machine-status]")).to_contain_text("last suspended")
    expect(_card(ui_page)).to_contain_text("suspended, because nobody needs it right now")
    expect(_card(ui_page).locator("iframe")).to_have_count(0)


def test_each_folder_says_what_may_be_done_in_it(ui, ui_page, world):
    use_machine(ui, "alpha")
    own = world.home / "own"
    for name in ("state", "inputs"):
        (own / name).mkdir(parents=True)
    world.run(ALPHA, tree=[{"path": str(own), "mode": "list"},
                           {"path": str(own / "state"), "mode": "rw"},
                           {"path": str(own / "inputs"), "mode": "ro"}]).next()
    ui_page.goto(f"{ui.url}/#/machine")
    expect(_card(ui_page)).to_contain_text(f"{own} (only what is named beneath it)")
    expect(_card(ui_page)).to_contain_text(f"{own}/inputs (read-only)")
    expect(_card(ui_page)).not_to_contain_text(f"{own}/state (")


def test_an_opened_screen_survives_the_polls_and_goes_with_the_screen(ui, ui_page, world):
    """Opening wakes the machine and takes the keyboard. The frame is the connection, so no poll and
    no failed read may touch it; a screen that is over must not leave a dead picture."""
    use_machine(ui, "alpha")
    use_machine(ui, "beta", screen=False, isolation="vm")
    ui_page.goto(f"{ui.url}/#/machine")
    card = _card(ui_page)
    expect(card.get_by_role("button", name="open screen")).to_be_visible()
    expect(_card(ui_page, "routines/beta").get_by_role("button")).to_have_count(0)
    card.get_by_role("button", name="open screen").click()
    frame = card.locator("iframe")
    expect(frame).to_have_attribute("src", re.compile(
        r"^/machine-view/vnc\.html\?.*path=machine-view%2Fwebsockify%3Flease%3D[0-9a-f]{32}$"))
    assert world.state()["state"] == "running"
    frame.evaluate("(f) => { f.sameFrame = true; }")

    ui_page.route("**/api/machine", lambda r: r.fulfill(status=500, json={"detail": "away"}))
    poll(ui_page)
    expect(ui_page.locator("[data-machine-status] .chip")).to_have_text("unknown")
    ui_page.unroute("**/api/machine")
    world.run(BETA).next()
    poll(ui_page)
    expect(ui_page.locator("[data-machine-status]")).to_contain_text("beta (a run")
    assert frame.evaluate("(f) => f.sameFrame === true"), "a poll rebuilt the frame"

    card.get_by_role("button", name="end this screen").click()
    confirm_modal(ui_page, "end the screen")
    expect(visible_toast(ui_page)).to_contain_text("screen ended")
    expect(frame).to_have_count(0)
    expect(card.get_by_role("button", name="open screen")).to_be_visible()


def test_a_screen_that_ends_elsewhere_closes_its_frame(ui, ui_page, world):
    use_machine(ui, "alpha")
    ui_page.goto(f"{ui.url}/#/machine")
    card = _card(ui_page)
    with ui_page.expect_response(re.compile(r"/api/machine$")):
        card.get_by_role("button", name="open screen").click()
    expect(card.locator("iframe")).to_have_count(1)
    poll(ui_page)
    world.ask("end_screen", user=ALPHA)
    poll(ui_page)
    expect(card.locator("iframe")).to_have_count(0)
    expect(card).to_contain_text("This screen has ended")


def test_a_screen_the_machine_refuses_says_why(ui, ui_page):
    use_machine(ui, "alpha")
    ui_page.goto(f"{ui.url}/#/machine")
    _card(ui_page).get_by_role("button", name="open screen").click()
    expect(visible_toast(ui_page)).to_contain_text("broker cannot be reached")
    expect(_card(ui_page)).to_contain_text("The screen was not opened")


def test_power_off_names_everybody_it_ends(ui, ui_page, world):
    use_machine(ui, "alpha")
    use_machine(ui, "beta")
    world.run(ALPHA).next()
    ui_page.goto(f"{ui.url}/#/machine")
    status = ui_page.locator("[data-machine-status]")
    expect(status).to_contain_text("needed by: alpha (a run")
    off = status.get_by_role("button", name="power off")
    off.click()
    dialog = ui_page.get_by_role("dialog")
    expect(dialog).to_contain_text("doing in it now: alpha.")
    world.run(BETA).next()                      # it began while the question was open
    confirm_modal(ui_page, "power off")
    expect(visible_toast(ui_page)).to_contain_text("routines/beta began to use the machine")
    assert world.state()["state"] == "running"
    off.click()
    expect(dialog).to_contain_text("alpha, beta")
    confirm_modal(ui_page, "power off")
    expect(status.locator(".chip")).to_have_text("off")
    expect(off).to_be_disabled()


def test_the_limits_are_saved_from_the_page(ui, ui_page):
    ui_page.goto(f"{ui.url}/#/machine")
    minutes = ui_page.locator('[data-limit="machine_idle_suspend_min"]')
    save = ui_page.locator("#view").get_by_role("button", name="save")
    expect(minutes).to_have_value("5")
    minutes.fill("0")
    expect(save).to_be_disabled()
    minutes.fill("12")
    save.click()
    expect(visible_toast(ui_page)).to_contain_text("machine settings saved")
    assert yaml.safe_load((ui.tmp / "config.yaml").read_text())["machine_idle_suspend_min"] == 12
    expect(save).to_be_disabled()


def test_the_page_fits_a_phone(ui, ui_page):
    use_machine(ui, "alpha")
    ui_page.set_viewport_size(PHONE)
    ui_page.goto(f"{ui.url}/#/machine")
    expect(_card(ui_page)).to_be_visible()
    round_trip(ui_page)
    assert ui_page.evaluate("() => document.documentElement.scrollWidth") <= PHONE["width"] + 1


def test_leaving_the_page_gives_the_screen_back(ui, ui_page, world, monkeypatch):
    from rsched.web.machine import viewers

    monkeypatch.setattr(viewers, "UNWATCHED_S", 0.3)
    use_machine(ui, "alpha")
    ui_page.goto(f"{ui.url}/#/machine")
    _card(ui_page).get_by_role("button", name="open screen").click()
    expect(_card(ui_page).locator("iframe")).to_have_count(1)
    ui_page.goto(f"{ui.url}/#/routines")
    until(lambda: not world.machine.leases, "the lease's end")
