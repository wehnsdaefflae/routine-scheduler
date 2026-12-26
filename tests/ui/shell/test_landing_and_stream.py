"""The page a visit opens on, and the live stream's reconnect."""

from __future__ import annotations

from playwright.sync_api import expect

from ui_helpers import until


def test_conversations_is_the_landing_page_and_first_in_nav(ui, ui_page):
    """A bare address opens the conversations with their composer; it is the first entry of the
    navigation and where the brand links; Routines has an address of its own."""
    import re

    ui.seed_run("uir", "20260730-070000", "finished", summary="ok")
    # first nav item is Conversations
    ui_page.goto(f"{ui.url}/#/routines")
    first = ui_page.locator("#nav a").first
    expect(first).to_have_text("Conversations")
    expect(first).to_have_attribute("data-nav", "conversations")
    # bare origin (empty hash) lands on conversations — the composer, not the routines dashboard
    ui_page.goto(ui.url)
    expect(ui_page.locator(".conv-new textarea")).to_be_visible()
    expect(ui_page.locator("[data-nav=conversations]")).to_have_class(re.compile(r"\bactive\b"))
    # the Routines dashboard is reachable at its own route
    ui_page.goto(f"{ui.url}/#/routines")
    expect(ui_page.locator("input.find[type=search]")).to_be_visible()
    expect(ui_page.locator("[data-nav=dashboard]")).to_have_class(re.compile(r"\bactive\b"))


def test_global_stream_remints_ticket_on_reconnect(ui, ui_page, monkeypatch):
    """A stream ticket opens one socket, so a reconnect needs a fresh one or it is refused for good
    and the console freezes on stale states. The server here ends each stream as it opens. A
    passive listener observes it: a routed socket closed from its handler blocks the sync API
    (F253)."""
    from urllib.parse import parse_qs, urlparse

    from rsched.web.live import streams

    async def ends_at_once(_bus):
        for _ in ():
            yield {}

    monkeypatch.setattr(streams, "bus_stream", ends_at_once)   # the server runs in-process
    seen: set[str] = set()

    def on_socket(ws):
        if "/api/events" in ws.url:
            seen.add(parse_qs(urlparse(ws.url).query).get("ticket", [""])[0])
    ui_page.on("websocket", on_socket)

    ui.seed_run("uir", "20260729-070000", "finished", summary="ok")
    ui_page.goto(f"{ui.url}/#/routines")
    # Wait for the second DISTINCT ticket rather than for a clock, so the test costs the
    # backoff it actually needs (~1 s) instead of a fixed sleep every run.
    until(lambda: len(seen) >= 2, what="a re-minted ticket", page=ui_page, timeout_s=8)
    assert len(seen) >= 2, (
        f"client did not re-mint a fresh ticket after the stream dropped (saw {len(seen)})")
