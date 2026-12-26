"""The corner preview of the agent desktops: which one it shows, for how long it keeps the frame,
and that it connects only when it is seen."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from screens import DESKTOP, DOCK_FOLDED, DOCK_OPEN, answering, dials
from ui_helpers import desktop, round_trip, run_desktops

ALPHA = "a" * 32
BETA = "b" * 32
FLEET = re.compile(r"/api/desktops$")


def _poll(page) -> None:
    """One read of the fleet, as the console makes when its tab comes back to the front, and what
    the page drew of it."""
    with page.expect_response(FLEET):
        page.evaluate("() => { document.dispatchEvent(new Event('visibilitychange')); }")
    round_trip(page)


def test_the_dock_previews_the_one_running_read_only(ui, ui_page, monkeypatch):
    """Where it rests open it connects at load, with that desktop's token, and takes neither keys
    nor pointer. Its title leads in place to the page that does, where the dock steps aside."""
    run_desktops(ui, monkeypatch, desktop("routines--uir", ALPHA, idle_s=2))
    answering(ui_page, DESKTOP)
    ui_page.set_viewport_size(DOCK_OPEN)
    ui_page.goto(f"{ui.url}/#/routines")
    dock = ui_page.locator("#desktop-dock")
    expect(dock.locator(".sd-which")).to_have_text("uir")
    frame = dock.locator("iframe.sd-frame")
    expect(frame).to_have_attribute("src", re.compile(ALPHA))
    expect(frame).to_have_attribute("src", re.compile("view_only=1"))
    expect(frame).to_have_css("pointer-events", "none")

    title = dock.get_by_role("link", name="Desktop")
    assert not title.get_attribute("target")
    title.click()
    expect(ui_page).to_have_url(re.compile(r"#/desktops$"))
    expect(dock).to_be_hidden()


def test_a_folded_dock_dials_nothing_until_it_is_opened(ui, ui_page, monkeypatch):
    """A preview nobody has looked at must not stream a desktop."""
    run_desktops(ui, monkeypatch, desktop("routines--uir", ALPHA))
    ui_page.set_viewport_size(DOCK_FOLDED)
    sockets = dials(ui_page, DESKTOP)
    ui_page.goto(f"{ui.url}/#/routines")
    dock = ui_page.locator("#desktop-dock")
    expect(dock.get_by_role("button", name="show")).to_be_visible()
    round_trip(ui_page)
    assert sockets == [], f"a folded dock dialled a desktop: {sockets}"
    dock.get_by_role("button", name="show").click()
    expect(dock.locator(".sd-note")).to_contain_text("screen unreachable")
    assert len(sockets) == 1, sockets
    assert sockets[0].endswith(f"token={ALPHA}"), sockets


def test_several_desktops_get_a_switcher_and_switching_redials(ui, ui_page, monkeypatch):
    """It opens on the one that was active last, and shows the one a person picks."""
    run_desktops(ui, monkeypatch, desktop("routines--uir", ALPHA, idle_s=1),
                 desktop("routines--two", BETA, idle_s=90))
    ui_page.set_viewport_size(DOCK_OPEN)
    sockets = dials(ui_page, DESKTOP)
    ui_page.goto(f"{ui.url}/#/routines")
    dock = ui_page.locator("#desktop-dock")
    pick = dock.locator("select.sd-switch")
    expect(pick).to_have_value("routines--uir")
    expect(dock.locator(".sd-note")).to_contain_text("screen unreachable")
    with ui_page.expect_event("websocket"):
        pick.select_option("routines--two")
    expect(dock.locator(".sd-note")).to_contain_text("screen unreachable")
    assert [s.rsplit("=", 1)[1] for s in sockets] == [ALPHA, BETA], sockets


def test_the_frame_outlives_polls_and_is_redialled_only_for_a_new_token(ui, ui_page,
                                                                       monkeypatch):
    """The connection IS the frame. A poll that brings a busier desktop, or that fails, leaves it
    alone; the same desktop with a new token is a new screen; and with the last desktop gone nothing
    stays connected behind the hidden dock."""
    broker = run_desktops(ui, monkeypatch, desktop("routines--uir", ALPHA))
    answering(ui_page, DESKTOP)
    ui_page.set_viewport_size(DOCK_OPEN)
    ui_page.goto(f"{ui.url}/#/routines")
    dock = ui_page.locator("#desktop-dock")
    frame = dock.locator("iframe.sd-frame")
    expect(frame).to_have_attribute("src", re.compile(ALPHA))
    frame.evaluate("(f) => { f.sameFrame = true; }")

    broker.desktops = [desktop("routines--uir", ALPHA, idle_s=400),
                       desktop("conversations--chat", BETA, idle_s=1)]
    _poll(ui_page)
    expect(dock.locator(".sd-switch option")).to_have_count(2)
    assert frame.evaluate("(f) => f.sameFrame === true"), "a poll rebuilt the frame"

    ui_page.route(FLEET, lambda r: r.fulfill(status=502, json={"detail": "broker away"}))
    _poll(ui_page)
    assert frame.evaluate("(f) => f.sameFrame === true"), "a failed poll rebuilt the frame"
    ui_page.unroute(FLEET)

    renewed = "c" * 32
    broker.desktops = [desktop("routines--uir", renewed)]
    _poll(ui_page)
    expect(frame).to_have_attribute("src", re.compile(renewed))
    assert not frame.evaluate("(f) => f.sameFrame === true")

    broker.desktops = []
    _poll(ui_page)
    expect(dock).to_be_hidden()
    expect(dock.locator(".sd-body > *")).to_have_count(0)
