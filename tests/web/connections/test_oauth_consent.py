"""An OAuth consent over the app, from the authorize URL to the stored connection: what is refused
before the person leaves the console, and that only the redirect belonging to a started flow stores
anything.
"""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from connection_builders import one_connection
from rsched.connections import exchange, store
from rsched.secrets import store as secrets
from rsched.web.connections import oauth
from rsched.web.connections.flows import PendingFlow, PendingFlows
from run_builders import hammer

CALENDAR = "openid https://www.googleapis.com/auth/calendar.readonly"
CALLBACK = "https://host.ts.net/oauth/callback"


@pytest.fixture
def client(api_client, monkeypatch):
    """A client of an instance with a public address and both providers' app credentials."""
    c, tmp = api_client
    monkeypatch.setattr(store, "connections_path", lambda: tmp / "connections.json")
    monkeypatch.setattr(oauth, "pending_flows", PendingFlows())     # otherwise process-global
    c.app.state.server.public_url = "https://host.ts.net"
    for provider in ("NOTION", "GOOGLE"):
        secrets.set_secret(f"{provider}_OAUTH_CLIENT_ID", f"{provider}-id")
        secrets.set_secret(f"{provider}_OAUTH_CLIENT_SECRET", f"{provider}-secret")
    return c


@pytest.fixture
def token_endpoint(monkeypatch):
    """The provider's token endpoint: answers with `answer`, and keeps what it was sent."""
    seen = {"answer": httpx.Response(200, json={"access_token": "AT",
                                                "workspace_name": "ACME Inc"})}

    def post(url, **kwargs):
        seen.update(kwargs, url=url)
        return seen["answer"]

    monkeypatch.setattr(exchange.httpx, "post", post)
    return seen


def _authorize(client, provider="notion", account="acme"):
    return client.post(f"/api/settings/oauth/{provider}/authorize-start",
                       json={"account": account})


def _start(client, provider="notion") -> tuple[str, dict]:
    """(the flow's id, the query of its authorize URL)."""
    r = _authorize(client, provider)
    assert r.status_code == 200, r.text
    query = parse_qs(urlparse(r.json()["authorize_url"]).query)
    return r.json()["flow_id"], {k: v[0] for k, v in query.items()}


def _polled(client, flow_id) -> str:
    return client.get(f"/api/settings/oauth/flow/{flow_id}").json()["status"]


def test_the_card_says_what_each_provider_still_needs(client):
    """A provider that asks for scopes has no default ones, so unset they are a visible gap."""
    secrets.delete_secret("NOTION_OAUTH_CLIENT_ID")
    body = client.get("/api/settings/oauth").json()
    rows = {p["id"]: p for p in body["providers"]}
    assert (body["public_url_set"], body["connections"]) == (True, [])
    assert (rows["notion"]["configured"], rows["google"]["configured"]) == (False, True)
    assert rows["notion"]["console_url"] == "https://www.notion.so/my-integrations"
    assert (rows["notion"]["scoped"], rows["notion"]["scopes_set"]) == (False, True)
    assert (rows["google"]["scoped"], rows["google"]["scopes_set"]) == (True, False)
    assert rows["google"]["scopes_key"] == "GOOGLE_OAUTH_SCOPES"


def test_the_authorize_url_carries_the_challenge_and_the_providers_own_parameters(client):
    _flow, asked = _start(client)
    assert (asked["client_id"], asked["redirect_uri"]) == ("NOTION-id", CALLBACK)
    assert (asked["response_type"], asked["code_challenge_method"]) == ("code", "S256")
    assert asked["code_challenge"] and asked["state"]
    assert asked["owner"] == "user"


def test_a_scoped_consent_asks_for_exactly_the_stored_scopes(client):
    secrets.set_secret("GOOGLE_OAUTH_SCOPES", CALENDAR)
    _flow, asked = _start(client, "google")
    assert (asked["scope"], asked["access_type"], asked["prompt"]) == (CALENDAR, "offline",
                                                                       "consent")


def _no_address(client):
    client.app.state.server.public_url = ""


def _no_credentials(_client):
    secrets.delete_secret("NOTION_OAUTH_CLIENT_ID")


@pytest.mark.parametrize(("provider", "account", "arrange", "named"), [
    ("notion", "acme", _no_address, "public_url"),
    ("notion", "acme", _no_credentials, "NOTION_OAUTH_CLIENT_ID"),
    ("google", "me", None, "GOOGLE_OAUTH_SCOPES"),
    ("notion", " ", None, "account label"),
    *[("notion", label, None, "cannot be stored")
      for label in ("Work Mail", "Acme", "me@example.com", "-x")],
])
def test_a_consent_that_cannot_end_well_is_refused_before_it_starts(client, provider, account,
                                                                   arrange, named):
    """Told only at the callback, the person has already signed in at the provider. A refused
    start registers no flow, which nobody could finish."""
    if arrange:
        arrange(client)
    r = _authorize(client, provider, account)
    assert r.status_code == 400
    assert named in r.json()["detail"]
    assert oauth.pending_flows._flows == oauth.pending_flows._ids_by_state == {}


def test_the_redirect_of_a_started_flow_stores_the_connection_once(client, token_endpoint):
    """The verifier goes only to the token endpoint, and a replayed redirect finds no flow."""
    flow_id, asked = _start(client)
    assert _polled(client, flow_id) == "pending"
    page = client.get("/oauth/callback", params={"state": asked["state"], "code": "the-code"},
                      headers={"Authorization": ""})
    assert page.status_code == 200 and "Connected" in page.text
    held = one_connection("notion", "acme")
    assert (held.access_token, held.label) == ("AT", "ACME Inc")
    assert (held.expires_at, held.refresh_token) == (0.0, "")
    assert "the-code" in str(token_endpoint) and "code_verifier" in str(token_endpoint)
    assert _polled(client, flow_id) == "connected"
    replay = client.get("/oauth/callback", params={"state": asked["state"], "code": "the-code"})
    assert replay.status_code == 400

    assert client.delete("/api/settings/oauth/notion/acme").status_code == 200
    assert one_connection("notion", "acme") is None
    assert client.delete("/api/settings/oauth/notion/acme").status_code == 404


@pytest.mark.parametrize(("params", "said", "status"), [
    ({"state": "forged", "code": "x"}, "unknown or expired", "pending"),
    ({"error": "access_denied<script>"}, "access_denied&lt;script&gt;", "error"),
    ({}, "No authorization code", "error"),
])
def test_any_other_redirect_stores_nothing_and_says_why(client, token_endpoint, params, said,
                                                        status):
    """The provider's words are the one outside text on the page, so they are escaped."""
    flow_id, asked = _start(client)
    page = client.get("/oauth/callback", params={"state": asked["state"], **params})
    assert page.status_code == 400
    assert said in page.text
    assert "url" not in token_endpoint
    assert store.list_connections() == []
    assert _polled(client, flow_id) == status


@pytest.mark.parametrize(("answer", "said"), [
    (httpx.Response(400, json={"error": "invalid_grant"}), "HTTP 400"),
    (httpx.Response(200, json={"token_type": "bearer"}), "no access_token")])
def test_a_code_the_provider_does_not_honour_stores_nothing(client, token_endpoint, caplog,
                                                           answer, said):
    """The page says only that it failed; the cause is in the daemon's log, and the code in neither."""
    token_endpoint["answer"] = answer
    flow_id, asked = _start(client)
    page = client.get("/oauth/callback", params={"state": asked["state"], "code": "the-code"})
    assert page.status_code == 502
    assert said in caplog.text
    assert "the-code" not in page.text + caplog.text
    assert store.list_connections() == []
    assert _polled(client, flow_id) == "error"


def test_the_public_address_is_an_absolute_url_and_used_at_once(client):
    url = "/api/settings/oauth/public-url"
    assert client.put(url, json={"public_url": "ftp://nope"}).status_code == 400
    assert client.app.state.server.public_url == "https://host.ts.net"
    assert client.put(url, json={"public_url": "https://h.ts.net/"}).status_code == 200
    assert _start(client)[1]["redirect_uri"] == "https://h.ts.net/oauth/callback"


def test_a_flow_is_claimed_once_and_settled_for_its_poll():
    """An expired flow is not brought back by settling it."""
    flows = PendingFlows()
    flow = PendingFlow("notion", "acme", CALLBACK)
    flows.add(flow)
    assert flows.claim(flow.state) is flow
    assert flows.claim(flow.state) is None and flows.claim("") is None
    flows.settle(flow, "error", "denied")
    settled = flows.get(flow.flow_id)
    assert (settled.status, settled.error) == ("error", "denied")

    gone = PendingFlow("notion", "late", CALLBACK, expires_at=0)
    flows.add(gone)
    flows.settle(gone, "connected")
    assert flows.get(gone.flow_id) is None


def test_concurrent_requests_share_the_flow_table_safely():
    """The handlers run on worker threads and every one of them prunes the table; unguarded, one
    iterates it while another changes it."""
    flows = PendingFlows()

    def churn(tag: int) -> None:
        for i in range(2000):
            flow = PendingFlow("notion", "acme", CALLBACK, flow_id=f"{tag}-{i}",
                               state=f"s-{tag}-{i}", code_verifier="v", expires_at=0)
            flows.add(flow)
            flows.get(flow.flow_id)
            flows.claim(flow.state)
            flows.settle(flow, "connected")

    assert hammer(churn) == []
    assert flows._flows == flows._ids_by_state == {}
