"""The pass that opens a relayed screen: a cookie the operator mints, for one screen and nothing
else, which is all a noVNC frame can carry when it asks for its own assets.
"""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from rsched.web.app import create_app
from rsched.web.screens import passes
from rsched.web.screens.screen import BROWSER, DESKTOP
from servers import TEST_TOKEN, make_test_server
from web_doubles import SteppedClock, stub_screen_upstream

AUTH = {"Authorization": f"Bearer {TEST_TOKEN}"}
PAGE = "http://novnc.test:6080/vnc.html"
both_screens = pytest.mark.parametrize("screen", [BROWSER, DESKTOP], ids=lambda s: s.key)


@pytest.fixture
def client(tmp_path, monkeypatch):
    """A client without a credential, over an app whose screens answer every asset."""
    stub_screen_upstream(monkeypatch, httpx.Response(200, content=b"// noVNC"))
    server = make_test_server(tmp_path, browser_view_url=PAGE, desktop_view_url=PAGE)
    with TestClient(create_app(server, with_scheduler=False)) as c:
        yield c


def _mint(client, screen, **headers):
    r = client.post(f"/api{screen.pass_route}", headers={**AUTH, **headers})
    assert r.status_code == 200, r.text
    return r


@both_screens
def test_the_frame_is_admitted_by_the_pass_alone(client, screen):
    """An iframe sends no header, and noVNC builds the addresses of its assets itself."""
    paths = [f"{screen.prefix}/{p}" for p in ("vnc.html", "app/ui.js", "app/styles/base.css")]
    assert [client.get(p).status_code for p in paths] == [401] * 3
    assert client.post(f"/api{screen.pass_route}").status_code == 401
    _mint(client, screen)
    assert [client.get(p).status_code for p in paths] == [200] * 3


@both_screens
def test_the_pass_is_sent_to_its_own_screen_and_opens_nothing_else(client, screen):
    """A cookie good for the API would make one embedded screen a credential for the console."""
    cookie = _mint(client, screen).headers["set-cookie"]
    [held] = client.cookies.jar
    assert (held.name, held.path) == (screen.cookie, screen.prefix)
    assert "HttpOnly" in cookie and "samesite=strict" in cookie.lower()
    bare = TestClient(client.app, cookies={screen.cookie: held.value})
    assert bare.get(f"{screen.prefix}/app/ui.js").status_code == 200
    assert bare.get("/api/routines").status_code == 401


def test_a_pass_opens_only_the_screen_it_was_minted_for(client):
    """The cookie's path keeps a browser from sending the wrong one, the store from accepting
    one sent anyway."""
    minted = {s: _mint(client, s).cookies[s.cookie] for s in (BROWSER, DESKTOP)}
    for screen, other in ((BROWSER, DESKTOP), (DESKTOP, BROWSER)):
        bare = TestClient(client.app, cookies={screen.cookie: minted[other]})
        assert bare.get(f"{screen.prefix}/app/ui.js").status_code == 401


@pytest.mark.parametrize(("forwarded", "secure"), [({}, False),
                                                   ({"x-forwarded-proto": "https, http"}, True)])
def test_the_pass_is_secure_behind_a_proxy_that_ends_the_tls(client, forwarded, secure):
    """The request itself reads `http` there, exactly where the user's own connection is
    encrypted."""
    assert ("Secure" in _mint(client, BROWSER, **forwarded).headers["set-cookie"]) is secure


def test_a_pass_lasts_as_long_as_a_screen_is_watched_and_then_ends(client, monkeypatch):
    """One that ran out within the hour would read as a flaky screen."""
    clock = SteppedClock()
    monkeypatch.setattr(passes, "time", clock)
    _mint(client, BROWSER)
    clock.advance(8 * 3600)
    assert client.get("/browser-view/vnc.html").status_code == 200
    clock.advance(passes.PASS_TTL_S)
    assert client.get("/browser-view/vnc.html").status_code == 401
