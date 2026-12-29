"""Connecting an account hands the person to the provider's own consent page, after saying what will
go wrong there, and never at the cost of the account that is already connected."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from connection_builders import one_connection
from rsched.connections import store
from rsched.connections.store import Connection
from rsched.secrets import store as secrets
from settings_page import open_settings_section, own_connections
from ui_helpers import round_trip, until

CONSENT = "https://accounts.google.com/o/oauth2/v2/auth"
PRIVATE = "192.168.1.20"
CAVEAT = (f"The redirect target {PRIVATE} is a private address (LAN, loopback or link-local). "
          "Google refuses an authorization request whose redirect_uri is a private IP before it "
          "shows any consent screen.")


@pytest.fixture
def consent(ui, ui_page, monkeypatch):
    """Open the card of a provider that is ready, whose consent begins with the caveat given.
    Returns what the page then asked the daemon for; its consent tabs are kept in the page."""
    own_connections(ui, monkeypatch)
    secrets.set_secret("NOTION_OAUTH_CLIENT_ID", "cid-ui")
    ui.server_cfg.public_url = f"http://{PRIVATE}:8820"

    def ready(caveat: str = "") -> list[tuple]:
        calls: list[tuple] = []

        def oauth(route):
            request = route.request
            calls.append((request.method, request.url.removeprefix(ui.url),
                          request.post_data_json if request.method == "POST" else None))
            if request.url.endswith("/authorize-start"):
                route.fulfill(json={"authorize_url": CONSENT, "flow_id": "f-ui",
                                    "caveat": caveat})
            elif "/oauth/flow/" in request.url:
                route.fulfill(json={"status": "pending"})
            else:
                route.fallback()

        ui_page.route(re.compile(r"/api/settings/oauth/"), oauth)
        ui_page.add_init_script("window.opened = [];"
                                "window.open = (url) => { window.opened.push(url); return null; };")
        open_settings_section(ui, ui_page, "connections")
        return calls

    return ready


def _opened(page) -> list[str]:
    return page.evaluate("window.opened")


def _connect(page):
    """Ask to connect the account "acme"; returns the dialog that a caveat opens."""
    notion = page.locator('[data-provider="notion"]')
    notion.locator("input").fill("acme")
    notion.get_by_role("button", name="connect").click()
    return page.locator(".modal-overlay .panel")


@pytest.mark.parametrize("answer", ["authorize anyway", "cancel"])
def test_a_consent_that_will_be_refused_is_said_before_its_tab_opens(
        ui_page, consent, answer):
    """The provider's own refusal explains nothing. It is a guess all the same, so the person may go
    on, and a no opens nothing."""
    consent(CAVEAT)
    dialog = _connect(ui_page)
    expect(dialog.locator(".dlg-msg")).to_contain_text(PRIVATE)
    expect(dialog.locator(".dlg-msg")).to_contain_text("private address")
    assert _opened(ui_page) == [], "the consent tab opened before the person was told"
    dialog.get_by_role("button", name=answer).click()
    expect(dialog).to_have_count(0)
    if answer != "cancel":
        until(lambda: _opened(ui_page), what="the consent tab", page=ui_page)
    round_trip(ui_page)
    assert _opened(ui_page) == ([] if answer == "cancel" else [CONSENT])


def test_a_consent_with_nothing_against_it_opens_at_once(ui_page, consent):
    """The way that works has no question in it."""
    consent()
    dialog = _connect(ui_page)
    until(lambda: _opened(ui_page), what="the consent tab", page=ui_page)
    expect(dialog).to_have_count(0)
    assert _opened(ui_page) == [CONSENT]


def test_reconnecting_never_disconnects_first(ui_page, consent):
    """The same consent again for the same account, which replaces the token only when it succeeds:
    an account taken away first would be left with none by a consent that fails. A row that needs it
    says so, and has the button forward."""
    store.set_connection(Connection(provider="notion", account="acme", access_token="AT"))
    store.set_connection(Connection(provider="notion", account="stale", access_token="OLD",
                                    needs_reauth=True))
    calls = consent()
    stale = ui_page.locator('[data-conn="notion:stale"]')
    expect(stale).to_contain_text("needs re-auth — reconnect")
    expect(stale.locator("[data-conn-reconnect]")).to_have_class(re.compile(r"\bprimary\b"))

    ui_page.locator('[data-conn="notion:acme"] [data-conn-reconnect]').click()
    until(lambda: _opened(ui_page), what="the consent tab", page=ui_page)
    round_trip(ui_page)
    assert [call for call in calls if call[1].endswith("/authorize-start")] == [
        ("POST", "/api/settings/oauth/notion/authorize-start", {"account": "acme"})]
    assert not [call for call in calls if call[0] == "DELETE"], calls
    assert one_connection("notion", "acme").access_token == "AT"
