"""A screen dock's connection IS its frame: what keeps the frame, what replaces it, and what a
retry of a lost one does. Both docks run the same viewer (`static/components/screens/viewer.js`)."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from ui_helpers import desktop, run_desktops

ALPHA = "a" * 32
BETA = "b" * 32
#: A live screen speaks first; this is all the dock's probe waits for.
RFB_BANNER = b"RFB 003.008\n"
FLEET = re.compile(r"/api/desktops$")


def _poll(page) -> None:
    """One read of the fleet, as the console makes when its tab comes back to the front."""
    with page.expect_response(FLEET):
        page.evaluate("() => { document.dispatchEvent(new Event('visibilitychange')); }")
    page.wait_for_timeout(150)                      # the subscribers have painted


def test_a_docks_frame_outlives_polls_and_is_redialled_only_for_a_new_token(ui, ui_page,
                                                                            monkeypatch):
    broker = run_desktops(ui, monkeypatch, desktop("routines--uir", ALPHA))
    ui_page.route_web_socket(re.compile(r"/desktop-view/websockify"),
                             lambda ws: ws.send(RFB_BANNER))
    ui_page.set_viewport_size({"width": 1960, "height": 950})       # wide: it rests open
    ui_page.goto(f"{ui.url}/#/routines")
    frame = ui_page.locator("#desktop-dock iframe.sd-frame")
    expect(frame).to_have_attribute("src", re.compile(ALPHA))
    frame.evaluate("(f) => { f.sameFrame = true; }")

    broker.desktops = [desktop("routines--uir", ALPHA, idle_s=400),
                       desktop("conversations--chat", BETA, idle_s=1)]
    _poll(ui_page)
    expect(ui_page.locator("#desktop-dock .sd-switch option")).to_have_count(2)
    assert frame.evaluate("(f) => f.sameFrame === true"), "a poll rebuilt the frame"

    ui_page.route(FLEET, lambda r: r.fulfill(status=502, json={"detail": "broker away"}))
    _poll(ui_page)
    assert frame.evaluate("(f) => f.sameFrame === true"), "a failed poll rebuilt the frame"
    ui_page.unroute(FLEET)

    # the same desktop restarted: a new token is a new screen
    renewed = "c" * 32
    broker.desktops = [desktop("routines--uir", renewed)]
    _poll(ui_page)
    expect(frame).to_have_attribute("src", re.compile(renewed))
    assert not frame.evaluate("(f) => f.sameFrame === true")


def test_retry_renews_the_pass_before_it_dials(ui, ui_page):
    """A pass expires, and a restarted daemon has none: the retry dialled without one, so the dock
    stayed unreachable until the page was reloaded."""
    ui.server_cfg.browser_view_url = "http://127.0.0.1:1/vnc.html"      # nothing answers there
    events: list[str] = []
    ui_page.on("request", lambda r: events.append("pass")
               if r.url.endswith("/api/browser-view/pass") else None)
    ui_page.on("websocket", lambda ws: events.append("dial")
               if "/browser-view/websockify" in ws.url else None)
    ui_page.set_viewport_size({"width": 1960, "height": 950})
    ui_page.goto(f"{ui.url}/#/routines")
    dock = ui_page.locator("#browser-dock")
    expect(dock).to_contain_text("screen unreachable")
    assert events == ["pass", "dial"]

    with ui_page.expect_event("websocket",
                              lambda ws: "/browser-view/websockify" in ws.url):
        dock.get_by_role("button", name="retry").click()
    expect(dock).to_contain_text("screen unreachable")
    assert events == ["pass", "dial", "pass", "dial"]
