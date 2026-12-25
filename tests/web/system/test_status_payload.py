"""What `/api/status` serves about this DEPLOYMENT's own addresses — where it can be REACHED,
which the process cannot derive from its own bind address. `tests/web/test_api.py` owns the payload's
process facts (version, build skew, llm_ready) and sits at its size ceiling; these fields are
here because they share one failure mode: a reader needing an absolute operator-facing link has
no way to build one unless the address is served.
"""

from __future__ import annotations

from servers import authed_client, make_test_server


def test_status_payload_carries_public_url(tmp_path):
    """D346: the external base a browser reaches this instance at is SERVED, set or empty."""
    server = make_test_server(tmp_path, public_url="https://host.ts.net")
    with authed_client(server) as client:
        assert client.get("/api/status").json()["public_url"] == "https://host.ts.net"


def test_an_unset_public_url_is_served_as_empty_rather_than_omitted(tmp_path):
    """An absent key and an unset address are different answers, and a reader that must decide
    between an absolute link and an in-app one can only tell them apart if the key is always
    there — the same contract `browser_view_url` keeps."""
    with authed_client(make_test_server(tmp_path)) as client:
        body = client.get("/api/status").json()
        assert "public_url" in body
        assert body["public_url"] == ""


def test_a_public_url_set_through_settings_is_what_status_then_serves(tmp_path):
    """The field is operator-settable at runtime (web/connections/card.py), so the payload must
    read the live server object rather than a value captured when the app was built."""
    server = make_test_server(tmp_path)
    with authed_client(server) as client:
        assert client.get("/api/status").json()["public_url"] == ""
        client.app.state.server.public_url = "https://later.ts.net"
        assert client.get("/api/status").json()["public_url"] == "https://later.ts.net"
