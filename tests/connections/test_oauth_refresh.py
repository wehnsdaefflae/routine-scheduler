"""The refresh pass: an expiring connection near its expiry gets a new token and keeps a rotated
refresh token, a refused grant is flagged, an outage is asked again, a person's fresher grant
wins, and one connection that raises costs no other its turn. No network: httpx is replaced."""

from __future__ import annotations

import time

import httpx
import pytest

from helpers import tmp_server
from rsched.connections import exchange, store
from rsched.connections.store import Connection
from rsched.daemon.oauth_refresh import OAuthRefreshManager
from rsched.health.stream import HEALTH_EVENTS_FILE
from rsched.secrets import store as secrets


class _Resp:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "connections_path", lambda: tmp_path / "connections.json")
    secrets.set_secret("GOOGLE_OAUTH_CLIENT_ID", "gid")     # google is an expiring provider
    secrets.set_secret("GOOGLE_OAUTH_CLIENT_SECRET", "gsec")


@pytest.fixture
def mgr(tmp_path):
    """The manager under a TMP routines home: its ItemGuard files health events under
    `<routines_home>/.control/`, so a bare ServerConfig() would write into the live instance."""
    return OAuthRefreshManager(tmp_server(tmp_path))


def _health(mgr) -> str:
    path = mgr.server.routines_home / ".control" / HEALTH_EVENTS_FILE
    return path.read_text("utf-8") if path.is_file() else ""


def test_refreshes_near_expiry_and_rotates(mgr, monkeypatch):
    store.set_connection(Connection(provider="google", account="me", access_token="OLD",
                                    refresh_token="RT1", expires_at=time.time() + 60))
    seen = {}

    def fake_post(url, **kw):
        seen["data"] = kw.get("data")
        return _Resp(200, {"access_token": "NEW", "refresh_token": "RT2", "expires_in": 3600})

    monkeypatch.setattr(exchange.httpx, "post", fake_post)
    mgr._refresh_due(time.time())
    conn = store.get_connection("google", "me")
    assert conn is not None
    assert conn.access_token == "NEW"
    assert conn.refresh_token == "RT2"                 # rotation persisted
    assert conn.expires_at > time.time() + 3000
    assert conn.needs_reauth is False
    assert seen["data"]["grant_type"] == "refresh_token"


@pytest.mark.parametrize("held", [
    pytest.param({"provider": "notion"}, id="a provider whose tokens do not expire"),
    pytest.param({"expires_at": 4000}, id="not due yet"),
    pytest.param({"expires_at": 60, "refresh_token": ""}, id="nothing to refresh with"),
    pytest.param({"expires_at": 60, "needs_reauth": True}, id="refused before"),
    pytest.param({"provider": "retired", "expires_at": 60}, id="a provider nobody knows")])
def test_a_connection_with_nothing_to_refresh_costs_no_request(mgr, monkeypatch, held):
    fields = {"provider": "google", "refresh_token": "RT", **held}
    if "expires_at" in fields:
        fields["expires_at"] += time.time()
    store.set_connection(Connection(account="me", access_token="AT", **fields))
    calls = []
    monkeypatch.setattr(exchange.httpx, "post", lambda *a, **k: calls.append(1))
    mgr._refresh_due(time.time())
    assert calls == []


def test_rejection_marks_reauth_and_the_record_is_the_notification(mgr, monkeypatch):
    """The Settings → Connections badge is the only surface: no daemon path sends a message
    by itself (docs/notifications.md)."""
    store.set_connection(Connection(provider="google", account="me", access_token="AT",
                                    refresh_token="RT", expires_at=time.time() + 60))
    monkeypatch.setattr(exchange.httpx, "post",
                        lambda *a, **k: _Resp(400, {"error": "invalid_grant"}))
    mgr._refresh_due(time.time())
    conn = store.get_connection("google", "me")
    assert conn is not None and conn.needs_reauth is True


@pytest.mark.parametrize("status", [503, 502, 429, 408])
def test_a_provider_hiccup_is_retried_not_a_refusal(mgr, monkeypatch, status):
    """Only a REFUSAL (RFC 6749 §5.2: 400, 401; some providers say 403) means the grant is
    dead. A flagged connection is withheld from every run until a person re-authorizes it, too
    high a price for an outage."""
    store.set_connection(Connection(provider="google", account="me", access_token="AT",
                                    refresh_token="RT", expires_at=time.time() + 60))
    monkeypatch.setattr(exchange.httpx, "post", lambda *a, **k: _Resp(status, {}))
    mgr._refresh_due(time.time())
    conn = store.get_connection("google", "me")
    assert conn is not None and conn.needs_reauth is False
    monkeypatch.setattr(exchange.httpx, "post",                 # the provider is back
                        lambda *a, **k: _Resp(200, {"access_token": "NEW", "expires_in": 3600}))
    mgr._refresh_due(time.time())
    conn = store.get_connection("google", "me")
    assert conn is not None and conn.access_token == "NEW"


@pytest.mark.parametrize("answer", [
    pytest.param(_Resp(200, {"access_token": "NEW", "expires_in": 3600}), id="renewed"),
    pytest.param(_Resp(400, {"error": "invalid_grant"}), id="refused")])
def test_a_grant_a_person_renewed_during_the_exchange_is_kept(mgr, monkeypatch, answer):
    """The exchange takes seconds outside the store's lock, and either outcome of it belongs to
    the grant it was made with."""
    store.set_connection(Connection(provider="google", account="me", access_token="OLD",
                                    refresh_token="RT1", expires_at=time.time() + 60))
    fresh = Connection(provider="google", account="me", access_token="PERSON",
                       refresh_token="RT-PERSON", expires_at=time.time() + 3600)

    def reauthorize_meanwhile(*_a, **_k):
        store.set_connection(fresh)
        return answer

    monkeypatch.setattr(exchange.httpx, "post", reauthorize_meanwhile)
    mgr._refresh_due(time.time())
    assert store.get_connection("google", "me") == fresh


@pytest.mark.parametrize("answer", [
    pytest.param(httpx.ConnectError("no route to host"), id="network"),
    pytest.param(_Resp(503, {}), id="outage"),
    pytest.param(_Resp(400, {"error": "invalid_grant"}), id="refused"),
    pytest.param(_Resp(200, {"token_type": "bearer"}), id="no token in the answer"),
    pytest.param(_Resp(200, ValueError("not JSON")), id="no JSON in the answer")])
def test_a_failed_refresh_names_the_connection_and_no_credential(mgr, monkeypatch, caplog, answer):
    store.set_connection(Connection(provider="google", account="me", access_token="AT-held",
                                    refresh_token="RT-held", expires_at=time.time() + 60))

    def post(*_a, **_k):
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(exchange.httpx, "post", post)
    with caplog.at_level("DEBUG"):
        mgr._refresh_due(time.time())
    assert "google:me" in caplog.text
    assert not [word for word in ("AT-held", "RT-held", "gsec") if word in caplog.text]
    kept = store.get_connection("google", "me")
    assert kept is not None and (kept.access_token, kept.refresh_token) == ("AT-held", "RT-held")


# -- per-connection isolation (tickguard) -----------------------------------------------------


def test_one_connection_that_raises_never_starves_the_rest_and_is_filed_once(mgr, monkeypatch):
    """`tickguard.ItemGuard` isolates each connection and files `scheduler_tick_error` ONCE, not
    once per pass, naming the connection."""
    for account in ("aaa", "zzz"):                     # iteration follows insertion order
        store.set_connection(Connection(provider="google", account=account, access_token="OLD",
                                        refresh_token="RT-" + account,
                                        expires_at=time.time() + 60))
    monkeypatch.setattr(exchange.httpx, "post",
                        lambda *a, **k: _Resp(200, {"access_token": "NEW", "expires_in": 3600}))
    real = mgr._refresh_one

    def refresh_one(conn, prov):
        if conn.account == "aaa":
            raise OSError("an unreadable connection record")
        real(conn, prov)

    monkeypatch.setattr(mgr, "_refresh_one", refresh_one)
    mgr._refresh_due(time.time())
    mgr._refresh_due(time.time())                      # the broken one is still due, still raises

    zzz = store.get_connection("google", "zzz")
    assert zzz is not None and zzz.access_token == "NEW", "the rest of the pass must get its turn"
    stream = _health(mgr)
    assert stream.count('"scheduler_tick_error"') == 1, "once until it next succeeds, not per pass"
    assert "google:aaa" in stream                      # the event names the failing connection


def test_a_successful_refresh_clears_the_filing(mgr, monkeypatch):
    """The once-only filing is keyed on the connection and DISCARDED when it next refreshes, so a
    later failure of the same connection is a new incident and is filed again — a latch that
    never cleared would hide every recurrence after the first."""
    store.set_connection(Connection(provider="google", account="me", access_token="OLD",
                                    refresh_token="RT", expires_at=time.time() + 60))
    monkeypatch.setattr(exchange.httpx, "post",
                        lambda *a, **k: _Resp(200, {"access_token": "NEW", "expires_in": 3600}))
    real = mgr._refresh_one
    boom = {"on": True}

    def refresh_one(conn, prov):
        if boom["on"]:
            raise OSError("the provider client blew up")
        real(conn, prov)

    monkeypatch.setattr(mgr, "_refresh_one", refresh_one)
    now = time.time()
    mgr._refresh_due(now)                              # raises — filed
    assert _health(mgr).count('"scheduler_tick_error"') == 1
    boom["on"] = False
    mgr._refresh_due(now)                              # succeeds — the guard forgets the key
    assert store.get_connection("google", "me").access_token == "NEW"
    boom["on"] = True
    mgr._refresh_due(now + 7200)                       # due again, raises again
    assert _health(mgr).count('"scheduler_tick_error"') == 2
