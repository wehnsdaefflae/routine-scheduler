"""A redirect target on a private address, which a provider refuses with an error page of its own
that explains nothing: the console names the cause before the user leaves it, and lets him go on.
"""

from __future__ import annotations

import pytest

from rsched.connections import redirecturi
from rsched.secrets import store as secrets
from rsched.web.connections import oauth
from rsched.web.connections.flows import PendingFlows


@pytest.mark.parametrize(("public_url", "host"), [
    ("http://192.168.0.128:8820", "192.168.0.128"), ("http://127.0.0.1:8820", "127.0.0.1"),
    ("https://host.ts.net", "")])
def test_a_consent_carries_the_caveat_and_can_be_started_all_the_same(api_client, monkeypatch,
                                                                     public_url, host):
    """Acceptance is the provider's call, so a refusal here would leave an operator who knows
    better no way through; and a target that works carries no warning."""
    client, _ = api_client
    monkeypatch.setattr(oauth, "pending_flows", PendingFlows())
    monkeypatch.setattr(redirecturi, "resolve_host", lambda _host: ["8.8.8.8"])
    for key, value in (("CLIENT_ID", "id"), ("CLIENT_SECRET", "s"), ("SCOPES", "openid")):
        secrets.set_secret(f"GOOGLE_OAUTH_{key}", value)
    client.app.state.server.public_url = public_url
    r = client.post("/api/settings/oauth/google/authorize-start", json={"account": "me"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["authorize_url"].startswith("https://accounts.google.com/")
    assert oauth.pending_flows.get(body["flow_id"]) is not None
    if host:
        assert all(word in body["caveat"] for word in (host, "private", "public_url"))
    else:
        assert body["caveat"] == ""


@pytest.mark.parametrize("host", [
    "10.0.0.5", "172.16.4.4:8820", "192.168.0.128:8820", "127.0.0.1:8820", "169.254.7.7",
    "[fd00::1]:8820", "[::1]:8820"])
def test_every_unroutable_range_is_named(host):
    caveat = redirecturi.private_host_caveat(f"http://{host}/oauth/callback")
    assert host.split("]")[0].strip("[").split(":88")[0] in caveat


@pytest.mark.parametrize("url", ["http://8.8.8.8/oauth/callback",
                                 "http://[2606:4700::1111]/oauth/callback", "",
                                 "not a url at all"])
def test_a_routable_or_unreadable_target_carries_no_caveat(url):
    assert redirecturi.private_host_caveat(url) == ""


def test_a_name_is_judged_by_the_address_it_resolves_to(monkeypatch):
    """One that does not resolve here may still resolve at the provider, so nothing is said."""
    monkeypatch.setattr(redirecturi, "resolve_host", lambda _host: ["192.168.0.128"])
    caveat = redirecturi.private_host_caveat("http://nas.local/oauth/callback")
    assert "nas.local" in caveat and "192.168.0.128" in caveat

    def unknown(_host):
        raise OSError("no such host")

    monkeypatch.setattr(redirecturi, "resolve_host", unknown)
    assert redirecturi.private_host_caveat("http://whatever.example/oauth/callback") == ""
