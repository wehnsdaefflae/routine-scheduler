"""The Desktops page: every running agent desktop as a card with its own screen, to be taken over
or stopped."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from ui_helpers import confirm_modal, desktop, elapse, round_trip, run_desktops, visible_toast

ALPHA = "a" * 32
BETA = "b" * 32
DATA = {"name": "data", "path": "/home/operator/data", "rw": False,
        "guest_path": "/home/operator/mnt/data"}
FLEET = re.compile(r"/api/desktops$")
POLL_MS = 5000           # how often the console reads the fleet


def test_an_instance_without_desktops_shows_no_door_to_them(ui, ui_page):
    """The page reached by hand says what is not configured, and leads to where it would be."""
    ui_page.goto(f"{ui.url}/#/desktops")
    view = ui_page.locator("#view")
    expect(view).to_contain_text("No agent desktops are configured")
    expect(view.locator("iframe")).to_have_count(0)
    ui_page.wait_for_load_state("networkidle")
    round_trip(ui_page)
    expect(ui_page.locator("#nav-desktops")).to_be_hidden()
    expect(ui_page.locator("#desktop-dock")).to_be_hidden()
    view.get_by_role("link", name="open Settings").click()
    expect(ui_page.locator("#sec-server")).to_be_in_viewport()


def test_with_nothing_running_the_link_shows_and_the_dock_does_not(ui, ui_page, monkeypatch):
    """The service is there, so its page is reached and says so. A preview of nothing is not."""
    run_desktops(ui, monkeypatch)
    with ui_page.expect_response(FLEET):
        ui_page.goto(f"{ui.url}/#/routines")
    expect(ui_page.locator("#nav-desktops")).to_be_visible()
    expect(ui_page.locator("#desktop-dock .sd-head")).to_have_count(1)
    round_trip(ui_page)
    expect(ui_page.locator("#desktop-dock")).to_be_hidden()

    ui_page.locator("#nav-desktops").click()
    expect(ui_page.locator("#view")).to_contain_text("No desktop is running")
    expect(ui_page.locator("#crumbs")).to_have_text("Desktops")


def test_each_running_desktop_is_a_card_with_its_own_interactive_screen(ui, ui_page,
                                                                       monkeypatch):
    """The card says whose it is and which folders it was given. Its token picks the screen, on the
    socket's path, the upstream's own address is nowhere in the page, and the corner preview steps
    aside: this page IS the screens."""
    run_desktops(ui, monkeypatch, desktop("routines--uir", ALPHA, folders=[DATA]),
                 desktop("conversations--chat", BETA, idle_s=60))
    ui_page.goto(f"{ui.url}/#/desktops")
    expect(ui_page.locator(".desktop-card")).to_have_count(2)

    uir = ui_page.locator('.desktop-card[data-desktop="routines--uir"]')
    expect(uir.get_by_role("link", name="uir")).to_have_attribute("href", "#/routine/uir")
    expect(uir).to_contain_text("data (read-only) → /home/operator/mnt/data")
    expect(uir.locator(".chip")).to_have_text("running")
    src = uir.locator("iframe.desktop-screen").get_attribute("src")
    assert src.startswith("/desktop-view/vnc.html?"), src
    assert f"path=desktop-view%2Fwebsockify%3Ftoken%3D{ALPHA}" in src, src
    assert "view_only" not in src, "this page takes the keyboard"
    assert "127.0.0.1:1" not in src

    chat = ui_page.locator('.desktop-card[data-desktop="conversations--chat"]')
    expect(chat.get_by_role("link", name="chat · conversation")).to_have_attribute(
        "href", "#/conversations/chat")
    expect(ui_page.locator("#desktop-dock")).to_be_hidden()


def test_a_poll_keeps_the_screens_and_drops_only_what_stopped(ui, ui_page, monkeypatch):
    """A frame that is rebuilt, or only moved, loads again, and the connection would drop under a
    person's hands at every poll."""
    broker = run_desktops(ui, monkeypatch, desktop("routines--uir", ALPHA),
                          desktop("routines--two", BETA))
    ui_page.clock.install()
    ui_page.goto(f"{ui.url}/#/desktops")
    expect(ui_page.locator(".desktop-card")).to_have_count(2)
    screen = ui_page.locator('[data-desktop="routines--uir"] iframe.desktop-screen')
    screen.evaluate("(f) => { f.sameFrame = true; }")

    broker.desktops = [d for d in broker.desktops if d["name"] == "routines--uir"]
    elapse(ui_page, POLL_MS)
    expect(ui_page.locator(".desktop-card")).to_have_count(1)
    assert screen.evaluate("(f) => f.sameFrame === true"), "a poll rebuilt the frame"


def test_stop_asks_first_then_powers_the_desktop_off(ui, ui_page, monkeypatch):
    """Work in it is lost, so the question names whose desktop it is, and a no stops nothing."""
    broker = run_desktops(ui, monkeypatch, desktop("routines--uir", ALPHA))
    ui_page.goto(f"{ui.url}/#/desktops")
    stop = ui_page.locator('.desktop-card[data-desktop="routines--uir"]').get_by_role(
        "button", name="stop")
    stop.click()
    dialog = ui_page.get_by_role("dialog")
    expect(dialog).to_contain_text("Stop uir's desktop?")
    dialog.get_by_role("button", name="cancel").click()
    expect(dialog).to_have_count(0)
    round_trip(ui_page)
    assert broker.stopped == []

    stop.click()
    confirm_modal(ui_page, "stop")
    expect(visible_toast(ui_page)).to_contain_text("desktop stopped")
    assert broker.stopped == ["routines--uir"]
    expect(ui_page.locator("#view")).to_contain_text("No desktop is running")
