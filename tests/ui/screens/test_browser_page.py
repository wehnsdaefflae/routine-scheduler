"""The shared browser's own page: its screen at full size through the console's origin, or what to
do about there being none."""

from __future__ import annotations

from playwright.sync_api import expect

from screens import DEAD_SCREEN
from ui_helpers import round_trip

UPSTREAM = "198.51.100.9"


def test_an_instance_without_a_screen_shows_no_door_and_says_what_is_missing(ui, ui_page):
    """Neither the nav entry nor the preview, and the page reached by hand names the setting as
    Settings shows it, with a link that lands on its section."""
    ui_page.goto(f"{ui.url}/#/browser")
    view = ui_page.locator("#view")
    for said in ("No browser screen is published", "websockify",
                 "Settings → Server → browser screen (noVNC) URL"):
        expect(view).to_contain_text(said)
    expect(view.locator("iframe")).to_have_count(0)
    ui_page.wait_for_load_state("networkidle")
    round_trip(ui_page)
    expect(ui_page.locator("#nav-browser")).to_be_hidden()
    expect(ui_page.locator("#browser-dock")).to_be_hidden()
    view.get_by_role("link", name="open Settings").click()
    expect(ui_page.locator("#sec-server")).to_be_in_viewport()


def test_the_screen_loads_through_the_console_and_never_from_the_upstream(ui, ui_page):
    """A page served over https may not open the insecure socket a raw upstream needs, and the
    upstream asks for a token no plain link can carry. So the page's frame and the preview's take the
    console's own relay, and the upstream is named and copied, and never opened."""
    ui.server_cfg.browser_view_url = f"http://{UPSTREAM}:6080/vnc.html"
    ui_page.goto(f"{ui.url}/#/browser")
    screen = ui_page.locator("iframe.browser-screen")
    expect(screen).to_have_count(1)
    preview = ui_page.evaluate("async () => (await import('/static/components/screens/relay.js'))"
                               ".screenSrc('browser-view', { viewOnly: true })")
    full = screen.get_attribute("src")
    for src in (full, preview):
        assert src.startswith("/browser-view/"), src
        assert UPSTREAM not in src, src
        assert "path=browser-view%2Fwebsockify" in src, src
    assert "view_only=1" in preview
    assert "view_only" not in full, "the full screen is the one that takes the keyboard"

    expect(ui_page.locator("#view code")).to_contain_text(UPSTREAM)
    expect(ui_page.get_by_role("button", name="copy upstream address")).to_have_count(1)
    links = ui_page.locator("#view a[href]").evaluate_all(
        "els => els.map(e => e.getAttribute('href'))")
    assert not [href for href in links if UPSTREAM in href]


def test_the_frames_own_requests_pass_the_gate(ui, ui_page):
    """A frame's scripts and its socket carry no header of the console's, so the page mints a pass
    before it mounts the frame. The gate let this one through: what it met was the dead upstream."""
    ui.server_cfg.browser_view_url = DEAD_SCREEN
    ui_page.goto(f"{ui.url}/#/browser")
    expect(ui_page.locator("iframe.browser-screen")).to_have_count(1)
    status = ui_page.evaluate("""async () => (await fetch('/browser-view/app/ui.js',
                                              { credentials: 'same-origin' })).status""")
    assert status == 502
