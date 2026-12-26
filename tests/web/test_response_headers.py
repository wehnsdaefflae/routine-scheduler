"""What the middleware puts on a response: the content security policy on every one, compression
where the client asks and the body is worth it, and a console that is revalidated on each load.
"""

from __future__ import annotations

import json

import pytest
from starlette.responses import Response

from helpers import idle_socket
from rsched.web.system.console import VENDOR_DIR

#: Exactly two directives: `script-src` would break the artifact viewer, `style-src` the console's
#: inline styles.
CSP = "object-src 'none'; frame-ancestors 'self'"
ASSET = "/static/app.js"


@pytest.fixture
def client(api_client):
    return api_client[0]


def _get(client, path: str, encoding: str):
    r = client.get(path, headers={"Accept-Encoding": encoding})
    assert r.status_code == 200
    return r


@pytest.mark.parametrize("path", ["/", "/sw.js", "/manifest.webmanifest", ASSET, "/api/status"])
def test_every_response_carries_the_policy(client, path):
    r = client.get(path)
    assert (r.status_code, r.headers["content-security-policy"]) == (200, CSP)


def test_a_refusal_carries_the_policy_too(client):
    """What nobody authenticated for is what a hostile page would try to frame."""
    r = client.get("/api/status", headers={"Authorization": "Bearer not-the-token"})
    assert (r.status_code, r.headers["content-security-policy"]) == (401, CSP)


def test_a_live_stream_still_connects(client):
    """No header pass may stand in the way of a socket's handshake."""
    ticket = client.post("/api/stream-ticket").json()["ticket"]
    idle_socket(client, f"/api/events?ticket={ticket}")


def test_the_console_is_revalidated_on_every_load(client):
    """A cached module of the build before a deploy would run against the new API."""
    for path in ("/", ASSET):
        assert client.get(path).headers["cache-control"] == "no-cache"


def test_a_large_body_is_compressed_for_a_client_that_asks(client):
    """The policy survives it: compression wraps the header pass, not the other way round."""
    plain, zipped = _get(client, ASSET, "identity"), _get(client, ASSET, "gzip")
    assert "content-encoding" not in plain.headers and len(plain.content) > 1024
    assert zipped.headers["content-encoding"] == "gzip"
    assert int(zipped.headers["content-length"]) < len(plain.content) // 2
    assert zipped.content == plain.content
    assert zipped.headers["content-security-policy"] == CSP


def test_an_api_payload_is_compressed_like_any_other_text(client):
    """The console polls its largest payload from every open tab."""
    big = json.dumps([{"id": i, "text": "x" * 200} for i in range(50)])

    @client.app.get("/api/zz-large")
    def _payload() -> Response:
        return Response(big, media_type="application/json")

    r = _get(client, "/api/zz-large", "gzip")
    assert r.headers["content-encoding"] == "gzip"
    assert int(r.headers["content-length"]) < len(big) // 2
    assert r.text == big


def test_a_small_body_is_left_alone(client):
    """Below the threshold compression costs more than it saves."""
    r = _get(client, "/api/status", "gzip")
    assert len(r.content) < 1024, "the status payload grew past the threshold"
    assert "content-encoding" not in r.headers
    assert r.headers["content-length"] == str(len(r.content))


def test_vendored_code_is_served_under_its_own_path_alone(client):
    """The sandboxed artifact frame, which holds no token, loads it from `/vendor`; under
    `/static` it would be one import away from the console's own origin."""
    script = next(p for p in sorted(VENDOR_DIR.rglob("*.js")))
    rel = script.relative_to(VENDOR_DIR).as_posix()
    r = client.get(f"/vendor/{rel}", headers={"Authorization": ""})
    assert r.status_code == 200 and r.content == script.read_bytes()
    assert "javascript" in r.headers["content-type"]
    for path in (f"/static/{rel}", f"/static/vendor/{rel}", f"/static/..%2Fvendor/{rel}"):
        assert client.get(path).status_code == 404
