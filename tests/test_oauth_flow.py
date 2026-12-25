"""OAuth connect flow over the real app: authorize-start builds a PKCE authorize URL, the public
/oauth/callback exchanges the code (httpx mocked) and stores the connection, and a bad/expired
`state` is rejected without storing anything. Both of the Settings page's pending-flow tables
(OAuth flows, GitHub device flows) survive concurrent worker threads."""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import pytest

from rsched.connections import exchange, store
from rsched.secrets import store as secrets
from rsched.web.connections import oauth as oauth_mod
from rsched.web.connections.flows import PendingFlow, PendingFlows
from run_builders import hammer


class _Resp:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload

    def json(self) -> dict:
        return self._payload


@pytest.fixture
def oauth_client(api_client, monkeypatch):
    client, tmp_path = api_client
    monkeypatch.setattr(store, "connections_path", lambda: tmp_path / "connections.json")
    client.app.state.server.public_url = "https://host.ts.net"
    secrets.set_secret("NOTION_OAUTH_CLIENT_ID", "cid-123")
    secrets.set_secret("NOTION_OAUTH_CLIENT_SECRET", "sek")
    # in-flight state is process-global; keep tests independent
    monkeypatch.setattr(oauth_mod, "pending_flows", PendingFlows())
    return client, tmp_path


def _start(client, account="acme"):
    r = client.post("/api/settings/oauth/notion/authorize-start", json={"account": account})
    assert r.status_code == 200, r.text
    body = r.json()
    state = parse_qs(urlparse(body["authorize_url"]).query)["state"][0]
    return body["flow_id"], state


def test_status_lists_providers(oauth_client):
    client, _ = oauth_client
    body = client.get("/api/settings/oauth").json()
    assert body["public_url_set"] is True
    notion = next(p for p in body["providers"] if p["id"] == "notion")
    assert notion["configured"] is True          # creds set in the fixture
    assert notion["console_url"] == "https://www.notion.so/my-integrations"
    assert body["connections"] == []


def test_authorize_url_has_pkce_and_notion_params(oauth_client):
    client, _ = oauth_client
    body = client.post("/api/settings/oauth/notion/authorize-start",
                       json={"account": "acme"}).json()
    q = parse_qs(urlparse(body["authorize_url"]).query)
    assert q["client_id"] == ["cid-123"]
    assert q["redirect_uri"] == ["https://host.ts.net/oauth/callback"]
    assert q["response_type"] == ["code"]
    assert q["code_challenge_method"] == ["S256"] and q["code_challenge"]
    assert q["owner"] == ["user"]                 # Notion-specific authorize_extra


@pytest.mark.parametrize("account", ["Work Mail", "Acme", "me@example.com", "-x"])
def test_a_label_the_store_would_refuse_is_refused_before_the_consent(oauth_client, account):
    """Asked only at the callback, the person signs in at the provider and is then told the code
    could not be exchanged."""
    client, _ = oauth_client
    r = client.post("/api/settings/oauth/notion/authorize-start", json={"account": account})
    assert r.status_code == 400 and "cannot be stored" in r.json()["detail"]


def test_authorize_requires_public_url(oauth_client):
    client, _ = oauth_client
    client.app.state.server.public_url = ""
    r = client.post("/api/settings/oauth/notion/authorize-start", json={"account": "a"})
    assert r.status_code == 400 and "public_url" in r.text


def test_authorize_requires_creds(oauth_client):
    client, _ = oauth_client
    secrets.delete_secret("NOTION_OAUTH_CLIENT_ID")
    r = client.post("/api/settings/oauth/notion/authorize-start", json={"account": "a"})
    assert r.status_code == 400 and "NOTION_OAUTH_CLIENT_ID" in r.text


def test_callback_exchanges_and_stores(oauth_client, monkeypatch):
    client, _ = oauth_client
    flow_id, state = _start(client, "acme")
    monkeypatch.setattr(exchange.httpx, "post",
                        lambda *a, **k: _Resp(200, {"access_token": "AT",
                                                    "workspace_name": "ACME Inc"}))
    page = client.get(f"/oauth/callback?state={state}&code=the-code")
    assert page.status_code == 200 and "Connected" in page.text
    conn = store.get_connection("notion", "acme")
    assert conn is not None and conn.access_token == "AT" and conn.label == "ACME Inc"
    assert conn.expires_at == 0.0 and conn.refresh_token == ""      # Notion: long-lived, no refresh
    # the flow now reads back as connected
    poll = client.get(f"/api/settings/oauth/flow/{flow_id}").json()
    assert poll["status"] == "connected"


def test_callback_bad_state_stores_nothing(oauth_client):
    client, _ = oauth_client
    _start(client, "acme")
    page = client.get("/oauth/callback?state=forged&code=x")
    assert page.status_code == 400 and "unknown or expired" in page.text
    assert store.get_connection("notion", "acme") is None


def test_callback_provider_error(oauth_client):
    client, _ = oauth_client
    _flow, state = _start(client, "acme")
    page = client.get(f"/oauth/callback?state={state}&error=access_denied")
    assert page.status_code == 400 and "access_denied" in page.text
    assert store.get_connection("notion", "acme") is None


def test_delete_connection(oauth_client, monkeypatch):
    client, _ = oauth_client
    _flow, state = _start(client, "acme")
    monkeypatch.setattr(exchange.httpx, "post",
                        lambda *a, **k: _Resp(200, {"access_token": "AT"}))
    client.get(f"/oauth/callback?state={state}&code=c")
    assert store.get_connection("notion", "acme") is not None
    r = client.delete("/api/settings/oauth/notion/acme")
    assert r.status_code == 200
    assert store.get_connection("notion", "acme") is None
    assert client.delete("/api/settings/oauth/notion/acme").status_code == 404


def test_needed_secrets_excludes_connection_tokens(oauth_client):
    client, tmp_path = oauth_client
    util = tmp_path / "library" / "utils" / "connu" / "main.py"
    util.parent.mkdir(parents=True, exist_ok=True)
    util.write_text(
        "# /// script\n# dependencies = []\n# ///\n"
        '"""connu — util needing tokens.\n\n'
        "usage: gu connu\ncalls: (none)\n"
        "secrets: NOTION_ACCESS_TOKEN, NOTION_TOKEN, FTP_SOURCES\n"
        "tags: test\nnet: outbound\nfs: roots\n"
        '"""\n', encoding="utf-8")
    entries = {n["key"]: n for n in client.get("/api/settings/secrets").json()["needed"]}
    assert "NOTION_ACCESS_TOKEN" not in entries       # engine-injected from a connection, not user-set
    assert "NOTION_TOKEN" in entries                  # the static-token alternative IS user-set
    assert "FTP_SOURCES" in entries
    # the declaring util's usage + doc ride along so the UI can show the secret's format
    assert entries["FTP_SOURCES"]["doc"]
    assert "connu" in entries["FTP_SOURCES"]["usage"]


def test_needed_secret_set_from_environment(oauth_client, monkeypatch):
    """F209: a declared secret provisioned via the daemon ENVIRONMENT (os.environ) — not the
    store file — reads as SET, because childenv.util_env injects it into a declaring util.
    Presence is the union of the store and os.environ; the store stays the only writable side.
    """
    client, tmp_path = oauth_client
    util = tmp_path / "library" / "utils" / "envu" / "main.py"
    util.parent.mkdir(parents=True, exist_ok=True)
    util.write_text(
        "# /// script\n# dependencies = []\n# ///\n"
        '"""envu — util needing an env secret.\n\n'
        "usage: gu envu\ncalls: (none)\n"
        "secrets: WEBAUTHSOURCES\ntags: test\nnet: outbound\nfs: roots\n"
        '"""\n', encoding="utf-8")
    # not in the store → reads unset
    entries = {n["key"]: n for n in client.get("/api/settings/secrets").json()["needed"]}
    assert entries["WEBAUTHSOURCES"]["set"] is False
    # provisioned via the environment → now reads set (the Webauthsources symptom, fixed)
    monkeypatch.setenv("WEBAUTHSOURCES", "provisioned-in-env")
    entries2 = {n["key"]: n for n in client.get("/api/settings/secrets").json()["needed"]}
    assert entries2["WEBAUTHSOURCES"]["set"] is True
    # never the value
    assert "provisioned-in-env" not in client.get("/api/settings/secrets").text


def _set_google(*, with_scopes: bool = True) -> None:
    secrets.set_secret("GOOGLE_OAUTH_CLIENT_ID", "gid")
    secrets.set_secret("GOOGLE_OAUTH_CLIENT_SECRET", "gsec")
    if with_scopes:
        secrets.set_secret(
            "GOOGLE_OAUTH_SCOPES",
            "openid https://www.googleapis.com/auth/calendar.readonly")
    else:
        secrets.delete_secret("GOOGLE_OAUTH_SCOPES")


def test_scoped_provider_requires_scopes_secret(oauth_client):
    """A scoped provider (Google) refuses to start consent when <PROVIDER>_OAUTH_SCOPES is unset —
    no hardcoded fallback, an explicit error naming the secret."""
    client, _ = oauth_client
    _set_google(with_scopes=False)
    r = client.post("/api/settings/oauth/google/authorize-start", json={"account": "me"})
    assert r.status_code == 400 and "GOOGLE_OAUTH_SCOPES" in r.text


def test_scoped_provider_uses_secret_scopes(oauth_client):
    """The consent request's scope param is exactly the secret's value (accepting comma/space)."""
    client, _ = oauth_client
    _set_google()
    body = client.post("/api/settings/oauth/google/authorize-start",
                       json={"account": "me"}).json()
    q = parse_qs(urlparse(body["authorize_url"]).query)
    assert q["scope"] == ["openid https://www.googleapis.com/auth/calendar.readonly"]
    assert q["access_type"] == ["offline"] and q["prompt"] == ["consent"]  # authorize_extra rides


def test_status_exposes_scope_config(oauth_client):
    client, _ = oauth_client
    _set_google(with_scopes=False)
    provs = {p["id"]: p for p in client.get("/api/settings/oauth").json()["providers"]}
    assert provs["google"]["scoped"] is True
    assert provs["google"]["scopes_key"] == "GOOGLE_OAUTH_SCOPES"
    assert provs["google"]["scopes_set"] is False        # secret not set yet → a visible gap
    assert provs["notion"]["scoped"] is False            # fixed-scope provider
    assert provs["notion"]["scopes_set"] is True         # N/A, never a gap


def test_set_public_url_validates(oauth_client):
    client, _ = oauth_client
    assert client.put("/api/settings/oauth/public-url",
                      json={"public_url": "ftp://nope"}).status_code == 400
    r = client.put("/api/settings/oauth/public-url", json={"public_url": "https://h.ts.net/"})
    assert r.status_code == 200
    assert r.json()["public_url"] == "https://h.ts.net"           # trailing slash trimmed
    assert client.app.state.server.public_url == "https://h.ts.net"


def test_concurrent_flow_bookkeeping_never_raises():
    """The handlers are sync, so FastAPI runs them on worker threads at once: authorize-start,
    the card's poll and the provider's callback all prune the one flow table. Unguarded, a
    prune iterated it while another thread changed it, or read a flow another prune had just
    dropped — "dictionary changed size during iteration" / KeyError, a 500 on whichever
    request lost (the same hammer over the unguarded table raised both)."""
    flows = PendingFlows()

    def churn(tag: int) -> None:
        for i in range(2000):
            flow = PendingFlow("notion", "acme", "https://h/oauth/callback", flow_id=f"{tag}-{i}",
                               state=f"s-{tag}-{i}", code_verifier="v", expires_at=0)
            flows.add(flow)                                       # born expired
            flows.get(flow.flow_id)
            flows.claim(flow.state)
            flows.settle(flow, "connected")

    assert hammer(churn) == []
    assert flows._flows == {} and flows._ids_by_state == {}


def test_concurrent_github_device_flows_never_raise(monkeypatch):
    """The Settings page's other pending-flow table, with the same hazard: device-start pruned
    the GitHub device flows inline while a poll or a resume popped from them on another
    worker thread — "dictionary changed size during iteration" against the unguarded table."""
    from rsched.connections import github

    monkeypatch.setattr(github, "_device_flows", {})

    def churn(tag: int) -> None:
        for i in range(2000):
            fid = f"{tag}-{i}"
            github._remember(fid, {"expires_at": 0})               # born expired
            github._pending(f"{tag}-{i - 1}")
            github._forget(fid)

    assert hammer(churn) == []
    assert github._device_flows == {}


def test_a_refused_authorize_start_leaves_no_flow_behind(oauth_client):
    """A scoped provider without its scopes secret is refused — after the flow used to be
    registered already, so a pending flow nobody could finish sat in the table for its TTL."""
    client, _ = oauth_client
    secrets.set_secret("GOOGLE_OAUTH_CLIENT_ID", "gcid")
    secrets.set_secret("GOOGLE_OAUTH_CLIENT_SECRET", "gsek")
    r = client.post("/api/settings/oauth/google/authorize-start", json={"account": "me"})
    assert r.status_code == 400
    flows = oauth_mod.pending_flows
    assert flows._flows == {} and flows._ids_by_state == {}


def test_a_flow_is_claimed_once_and_settled_for_its_poll():
    """The callback's `state` is single-use; the card still polls the flow by id, and an expired
    flow is not brought back by settling it."""
    flows = PendingFlows()
    flow = PendingFlow("notion", "acme", "https://h/oauth/callback")
    flows.add(flow)
    assert flows.claim(flow.state) is flow
    assert flows.claim(flow.state) is None and flows.claim("") is None
    flows.settle(flow, "error", "denied")
    settled = flows.get(flow.flow_id)
    assert settled is not None and (settled.status, settled.error) == ("error", "denied")

    gone = PendingFlow("notion", "late", "https://h/oauth/callback", expires_at=0)
    flows.add(gone)
    assert flows.get(gone.flow_id) is None
    flows.settle(gone, "connected")
    assert flows.get(gone.flow_id) is None
