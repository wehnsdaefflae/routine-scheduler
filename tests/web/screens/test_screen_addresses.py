"""Which upstream address a relayed screen may dial: scheme and host come from the operator's
setting, and what the browser sends chooses an asset below it, or one screen, and nothing else.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from rsched.web.screens.screen import BROWSER, MACHINE, screen_for_path

TOKEN = "0123456789abcdef0123456789abcdef"      # the shape the machine's broker makes
PAGE = "http://10.0.0.5:6080/vnc.html"
both_screens = pytest.mark.parametrize("screen", [BROWSER, MACHINE], ids=lambda s: s.key)


def _configured(url: str) -> SimpleNamespace:
    """A server whose two screens are both the noVNC page at `url`."""
    return SimpleNamespace(browser_view_url=url, machine_view_url=url)


@both_screens
@pytest.mark.parametrize(("configured", "path", "expected"), [
    (PAGE, "", PAGE),
    (PAGE, "app/styles/base.css", "http://10.0.0.5:6080/app/styles/base.css"),
    (PAGE, "websockify", "http://10.0.0.5:6080/websockify"),
    ("http://10.0.0.5:6080", "vnc.html", PAGE),
    (f"{PAGE}?resize=scale", "app/ui.js", "http://10.0.0.5:6080/app/ui.js"),
    ("", "vnc.html", None),
])
def test_an_asset_is_a_sibling_of_the_configured_page(screen, configured, path, expected):
    """The page's own query is the page's; with nothing configured there is no target to guess."""
    assert screen.upstream_for(_configured(configured), path) == expected


@both_screens
@pytest.mark.parametrize("path", [
    "../../etc/passwd", "/absolute", "a/../../b",
    "..%2f..%2fetc",             # the separator still encoded
    "%2e%2e/%2e%2e/etc",         # the dots still encoded, to a server that decodes them
    "%252e%252e/etc",            # encoded twice: the router's pass leaves one to go
    ".%2E/etc",
])
def test_an_asset_path_that_climbs_out_is_refused(screen, path):
    """The browser chose the path, so the upstream's own hygiene is not relied on."""
    with pytest.raises(ValueError, match="path"):
        screen.upstream_for(_configured(PAGE), path)


@pytest.mark.parametrize(("page", "socket"), [
    (PAGE, "ws://10.0.0.5:6080/websockify"),
    ("https://novnc.example/novnc/vnc.html", "wss://novnc.example/novnc/websockify"),
])
def test_the_socket_goes_to_the_configured_host_with_at_most_the_screens_token(page, socket):
    """The browser has one screen, so a token its caller adds is no parameter to pass on."""
    assert BROWSER.ws_upstream_for(_configured(page), TOKEN) == socket
    assert MACHINE.ws_upstream_for(_configured(page), TOKEN) == f"{socket}?token={TOKEN}"


@both_screens
def test_an_unconfigured_screen_has_no_socket(screen):
    assert screen.ws_upstream_for(_configured(""), TOKEN) is None


@pytest.mark.parametrize("token", [
    "", TOKEN[:-1], TOKEN.upper(),
    TOKEN + "&host=10.0.0.1",                  # a second parameter smuggled in
    "../../etc/passwd" + "0" * 16,
    "routines--alpha",                         # a user's NAME: guessable, and never the key
])
def test_a_screens_token_of_any_other_shape_is_refused(token):
    with pytest.raises(ValueError, match="32 hex"):
        MACHINE.ws_upstream_for(_configured(PAGE), token)


@pytest.mark.parametrize(("path", "screen"), [
    ("/machine-view/app/ui.js", MACHINE), ("/browser-view", BROWSER),
    ("/machine-viewer/x", None), ("/api/machine", None)])
def test_a_path_belongs_to_a_screen_by_whole_segments(path, screen):
    assert screen_for_path(path) is screen


def test_each_screen_shows_its_door_the_credential_that_door_checks(monkeypatch, tmp_path):
    """The browser's is a stored secret and the machine's is the key its broker made: a stored one
    would never match. With none to read no header is sent, and the door's own refusal names what
    is missing."""
    store = "rsched.secrets.store.load_secrets"
    monkeypatch.setenv("MACHINE_CONTROL", str(tmp_path))
    monkeypatch.setattr(store, lambda: {"BROWSER_CDP_TOKEN": " cdp\n"})
    assert BROWSER.auth_headers() == {"Authorization": "Bearer cdp"}
    assert MACHINE.auth_headers() == {}
    (tmp_path / "key").write_text("made-by-the-broker\n", encoding="ascii")
    assert MACHINE.auth_headers() == {"Authorization": "Bearer made-by-the-broker"}
    monkeypatch.setattr(store, dict)
    assert BROWSER.auth_headers() == {}

    def unreadable() -> dict:
        raise PermissionError("secrets.env")

    monkeypatch.setattr(store, unreadable)
    assert BROWSER.auth_headers() == {}
