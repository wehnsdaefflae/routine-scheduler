"""The corner preview of the shared browser: where it rests open, when it takes the one seat at the
screen, and when it gives it back."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from screens import (
    BROWSER,
    DEAD_SCREEN,
    DOCK_FOLDED,
    DOCK_OPEN,
    answering,
    dials,
    go_to,
)
from ui_helpers import round_trip

FOLDED = re.compile(r"\bsd-collapsed\b")


@pytest.fixture
def dock(ui, ui_page):
    ui.server_cfg.browser_view_url = DEAD_SCREEN
    return ui_page.locator("#browser-dock")


def test_the_two_ways_to_the_full_screen_differ_in_where_they_open(ui, ui_page, dock):
    """The preview is read beside something else, so its link takes a new tab, with no handle back
    into this one, and the page under it stays. The nav entry goes there in place, where the preview
    steps aside: the page IS this screen."""
    ui_page.goto(f"{ui.url}/#/routines")
    chip = dock.get_by_role("link", name="Browser")
    expect(chip).to_have_attribute("rel", "noopener")
    with ui_page.expect_popup() as popup:
        chip.click()
    full = popup.value
    expect(full).to_have_url(re.compile(r"#/browser$"))
    expect(full.locator("iframe.browser-screen")).to_have_count(1)
    full.close()
    expect(ui_page).to_have_url(re.compile(r"#/routines$"))

    ui_page.locator("#nav-browser").click()
    expect(ui_page).to_have_url(re.compile(r"#/browser$"))
    expect(ui_page.locator("iframe.browser-screen")).to_have_count(1)
    expect(dock).to_be_hidden()
    expect(ui_page.locator("#crumbs")).to_have_text("Browser")


def test_a_screen_that_is_down_is_a_note_with_a_way_on(ui, ui_page, dock):
    """The screen's own page loads and its socket is accepted with nothing behind them, so only a
    byte from the screen earns a frame. Without one the dock says so, and offers the full page."""
    ui_page.set_viewport_size(DOCK_OPEN)
    ui_page.goto(f"{ui.url}/#/routines")
    expect(dock.locator(".sd-note")).to_contain_text("screen unreachable")
    expect(dock.locator("iframe.sd-frame")).to_have_count(0)
    expect(dock.get_by_role("link", name="open the full page")).to_have_attribute(
        "href", "#/browser")


def test_a_retry_renews_the_pass_before_it_dials(ui, ui_page, dock):
    """A pass expires, and a restarted daemon knows none of the old ones: dialled without a new one,
    a retry could only fail again."""
    events: list[str] = []
    ui_page.on("request", lambda r: events.append("pass")
               if r.url.endswith("/api/browser-view/pass") else None)
    ui_page.on("websocket", lambda ws: events.append("dial")
               if "/browser-view/websockify" in ws.url else None)
    ui_page.set_viewport_size(DOCK_OPEN)
    ui_page.goto(f"{ui.url}/#/routines")
    expect(dock).to_contain_text("screen unreachable")
    assert events == ["pass", "dial"]
    with ui_page.expect_event("websocket", lambda ws: "/browser-view/websockify" in ws.url):
        dock.get_by_role("button", name="retry").click()
    expect(dock).to_contain_text("screen unreachable")
    assert events == ["pass", "dial"] * 2


def test_a_wide_console_connects_at_load_and_remembers_a_dock_put_away(ui, ui_page, dock):
    """On screen from the first paint, so it connects then. Folded by choice it stays folded over a
    reload and waits for the click."""
    ui_page.set_viewport_size(DOCK_OPEN)
    sockets = dials(ui_page, BROWSER)
    ui_page.goto(f"{ui.url}/#/routines")
    expect(dock.locator(".sd-note")).to_contain_text("screen unreachable")
    expect(dock).not_to_have_class(FOLDED)
    assert len(sockets) == 1, sockets

    dock.get_by_role("button", name="hide").click()
    expect(dock).to_have_class(FOLDED)
    ui_page.reload()
    expect(dock.get_by_role("button", name="show")).to_be_visible()
    expect(dock).to_have_class(FOLDED)
    round_trip(ui_page)
    assert len(sockets) == 1, f"a dock folded by choice connected at load: {sockets}"
    dock.get_by_role("button", name="show").click()
    expect(dock.locator(".sd-note")).to_contain_text("screen unreachable")
    assert len(sockets) == 2, sockets


def test_a_narrower_console_folds_the_dock_and_leaves_the_seat_free(ui, ui_page, dock):
    """There an open dock lies over the page's own controls, so it rests folded and folds again at
    the next page. The screen admits one viewer, so nothing is dialled until the first opening, and
    putting the dock away keeps what that one found."""
    ui_page.set_viewport_size(DOCK_FOLDED)
    sockets = dials(ui_page, BROWSER)
    ui_page.goto(f"{ui.url}/#/routines")
    expect(dock.get_by_role("button", name="show")).to_be_visible()
    expect(dock).to_have_class(FOLDED)
    round_trip(ui_page)
    assert sockets == [], f"a folded dock dialled the screen: {sockets}"
    expect(dock.locator(".sd-note")).to_have_count(0)

    dock.get_by_role("button", name="show").click()
    expect(dock).not_to_have_class(FOLDED)
    expect(dock.locator(".sd-note")).to_contain_text("screen unreachable")
    dock.get_by_role("button", name="hide").click()
    expect(dock).to_have_class(FOLDED)
    expect(dock.locator(".sd-note")).to_contain_text("screen unreachable")
    dock.get_by_role("button", name="show").click()
    round_trip(ui_page)
    assert len(sockets) == 1, f"folding hung up on the screen: {sockets}"

    go_to(ui_page, "#/settings")
    expect(dock).to_have_class(FOLDED)


def test_the_dock_gives_its_frame_up_on_the_browsers_page_and_takes_it_again(ui, ui_page, dock):
    """The connection IS the frame, so a dock that only hid would keep a second viewer on the
    screen behind the page that shows it. Off that page the dock connects anew."""
    answering(ui_page, BROWSER)
    ui_page.set_viewport_size(DOCK_OPEN)
    ui_page.goto(f"{ui.url}/#/routines")
    expect(dock.locator("iframe.sd-frame")).to_have_count(1)
    expect(dock).to_contain_text("read-only")
    expect(dock.locator("iframe.sd-frame")).to_have_css("pointer-events", "none")

    go_to(ui_page, "#/browser")
    expect(dock).to_be_hidden()
    expect(ui_page.locator("iframe.browser-screen")).to_have_count(1)
    expect(dock.locator(".sd-body > *")).to_have_count(0)

    go_to(ui_page, "#/routines")
    expect(dock).to_be_visible()
    expect(dock.locator("iframe.sd-frame")).to_have_count(1)


@pytest.mark.parametrize(("viewport", "dials_on_leaving"), [(DOCK_OPEN, 1), (DOCK_FOLDED, 0)],
                         ids=["resting-open", "resting-folded"])
def test_a_console_opened_on_the_browsers_page_leaves_the_seat_to_it(
        ui, ui_page, dock, viewport, dials_on_leaving):
    """The hidden dock would take the one seat for a preview nobody can see. Leaving the page is its
    first connection, where it rests open, and none where it rests folded."""
    ui_page.set_viewport_size(viewport)
    sockets = dials(ui_page, BROWSER)     # the page's own frame never dials: its document is a 502
    ui_page.goto(f"{ui.url}/#/browser")
    expect(dock.locator(".sd-head")).to_have_count(1)        # mounted, and hidden on this page
    expect(dock).to_be_hidden()
    round_trip(ui_page)
    assert sockets == [], f"the hidden dock dialled the screen: {sockets}"

    go_to(ui_page, "#/routines")
    expect(dock).to_be_visible()
    if dials_on_leaving:
        expect(dock.locator(".sd-note")).to_contain_text("screen unreachable")
    round_trip(ui_page)
    assert len(sockets) == dials_on_leaving, sockets
