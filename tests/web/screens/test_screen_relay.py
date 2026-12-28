"""What passes through a screen's relay: noVNC's assets and the VNC stream, with the bearer of the
upstream's door, and never a hop the upstream chose.
"""

from __future__ import annotations

import socket
import threading

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from rsched.secrets import store as secrets
from rsched.web.screens import relay
from rsched.web.screens.screen import BROWSER, MACHINE
from servers import authed_client, make_test_server
from web_doubles import stub_screen_upstream

TOKEN = "0123456789abcdef0123456789abcdef"
PAGE = "http://novnc.test:6080/vnc.html"
every_screen = pytest.mark.parametrize("screen", [BROWSER, MACHINE], ids=lambda s: s.key)


@pytest.fixture
def client(tmp_path, monkeypatch):
    """The operator's client, over an app with both screens configured and both bearers there."""
    secrets.set_secret("BROWSER_CDP_TOKEN", "browser-bearer")
    monkeypatch.setenv("MACHINE_CONTROL", str(tmp_path))
    (tmp_path / "key").write_text("machine-bearer", encoding="ascii")
    with authed_client(make_test_server(tmp_path, browser_view_url=PAGE,
                                        machine_view_url=PAGE)) as c:
        yield c


@pytest.fixture
def dialled(monkeypatch):
    """What the relay opened its upstream socket with. That socket sends one frame and ends."""
    seen = {}

    class Upstream:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

        async def __aiter__(self):
            yield b"RFB 003.008\n"

        async def send(self, _data):
            return None

    def connect(url, **kwargs):
        seen.update(kwargs, url=url)
        return Upstream()

    monkeypatch.setattr(relay, "_Dial", connect)
    return seen


@every_screen
def test_an_asset_comes_back_with_its_type_for_the_doors_bearer(client, monkeypatch, screen):
    """The page's query goes along: the console asks for `view_only` with it."""
    asked = stub_screen_upstream(monkeypatch, httpx.Response(
        200, headers={"content-type": "text/html", "connection": "close"}, content=b"<html>"))
    query = f"autoconnect=1&path=websockify%3Ftoken%3D{TOKEN}&view_only=1"
    r = client.get(f"{screen.prefix}/vnc.html?{query}")
    assert (r.status_code, r.text) == (200, "<html>")
    assert r.headers["content-type"].startswith("text/html")
    assert "connection" not in r.headers
    assert asked["url"] == f"{PAGE}?{query}"
    assert asked["headers"] == {
        "Authorization": f"Bearer {screen.key}-bearer"}


@every_screen
def test_a_redirect_of_the_upstream_is_refused_and_named(client, monkeypatch, screen):
    """This process reaches networks its caller does not, so a followed redirect would fetch from
    them for whoever controls the upstream."""
    asked = stub_screen_upstream(monkeypatch, httpx.Response(
        302, headers={"location": "http://169.254.169.254/latest/meta-data/"},
        content=b"never-fetched"))
    r = client.get(f"{screen.prefix}/app/ui.js")
    assert r.status_code == 502
    assert asked["follow_redirects"] is False
    assert "169.254.169.254" in r.text and screen.label in r.text
    assert "never-fetched" not in r.text


@every_screen
def test_an_upstream_that_does_not_answer_is_named(client, monkeypatch, screen):
    """A blank frame would say nothing about what is wrong."""
    stub_screen_upstream(monkeypatch, httpx.ConnectError("refused"))
    r = client.get(f"{screen.prefix}/vnc.html")
    assert r.status_code == 502
    assert f"the {screen.label} upstream did not answer" in r.text


@every_screen
def test_an_unconfigured_screen_names_the_setting(client, screen):
    setattr(client.app.state.server, screen.config_field, "")
    for r in (client.get(f"{screen.prefix}/vnc.html"), client.post(f"/api{screen.pass_route}")):
        assert r.status_code == 503
        assert screen.config_field in r.text


@every_screen
def test_a_path_that_climbs_out_never_reaches_the_upstream(client, monkeypatch, screen):
    asked = stub_screen_upstream(monkeypatch, httpx.Response(200))
    assert client.get(f"{screen.prefix}/..%2f..%2fetc%2fpasswd").status_code == 400
    assert asked == {}


@every_screen
def test_the_stream_is_dialled_with_the_doors_bearer_and_reaches_the_browser(client, dialled,
                                                                             screen):
    client.post(f"/api{screen.pass_route}")
    with client.websocket_connect(f"{screen.prefix}/websockify?token={TOKEN}") as ws:
        assert ws.receive_bytes() == b"RFB 003.008\n"
    query = f"?token={TOKEN}" if screen.takes_token else ""
    assert dialled["url"] == f"ws://novnc.test:6080/websockify{query}"
    assert dialled["additional_headers"] == {
        "Authorization": f"Bearer {screen.key}-bearer"}


@every_screen
@pytest.mark.parametrize("asked", [None, ["binary"], ["chat"]])
def test_the_browser_is_answered_only_with_a_subprotocol_it_asked_for(client, dialled, screen,
                                                                      asked):
    """noVNC asks for none, and every browser ends a handshake that is answered with one."""
    client.post(f"/api{screen.pass_route}")
    with client.websocket_connect(f"{screen.prefix}/websockify?token={TOKEN}",
                                  subprotocols=asked) as ws:
        assert ws.accepted_subprotocol == ("binary" if asked == ["binary"] else None)
    assert dialled


@every_screen
def test_a_redirect_of_the_socket_is_not_followed(client, screen):
    """The library follows one to any host by itself, so this dials a real upstream that sends the
    relay to a second one, and nothing may knock there."""
    with socket.create_server(("127.0.0.1", 0)) as door, \
            socket.create_server(("127.0.0.1", 0)) as inner:
        def redirect() -> None:
            conn, _ = door.accept()
            with conn:
                conn.recv(65536)
                conn.sendall(b"HTTP/1.1 302 Found\r\nContent-Length: 0\r\nConnection: close\r\n"
                             b"Location: ws://127.0.0.1:%d/\r\n\r\n" % inner.getsockname()[1])

        threading.Thread(target=redirect, daemon=True).start()
        setattr(client.app.state.server, screen.config_field,
                f"http://127.0.0.1:{door.getsockname()[1]}/vnc.html")
        client.post(f"/api{screen.pass_route}")
        with client.websocket_connect(f"{screen.prefix}/websockify?token={TOKEN}",
                                      subprotocols=["binary"]) as ws, \
                pytest.raises(WebSocketDisconnect) as ended:
            ws.receive_bytes()
        inner.setblocking(False)
        with pytest.raises(BlockingIOError):          # nobody is waiting to be let in
            inner.accept()
    assert ended.value.code == 1011


def _refused_socket(client, address: str) -> int:
    """The close code of a handshake the relay turned down."""
    with pytest.raises(WebSocketDisconnect) as refused, client.websocket_connect(address):
        pass
    return refused.value.code


@pytest.mark.parametrize("query", ["", "?token=routines--alpha", f"?token={TOKEN}x"])
def test_a_token_of_the_wrong_shape_is_refused_before_dialling(client, dialled, query):
    client.post(f"/api{MACHINE.pass_route}")
    assert _refused_socket(client, f"/machine-view/websockify{query}") == 1008
    assert dialled == {}


def test_a_socket_needs_the_pass_of_its_own_screen(client, dialled):
    """The bearer header does not open it either: a handshake is judged by the pass alone."""
    address = f"/machine-view/websockify?token={TOKEN}"
    assert _refused_socket(client, address) == 1008
    minted = client.post(f"/api{BROWSER.pass_route}").cookies[BROWSER.cookie]
    assert _refused_socket(TestClient(client.app, cookies={MACHINE.cookie: minted}),
                           address) == 1008
    assert dialled == {}
