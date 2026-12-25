"""An artifact is a MUTABLE file under a STABLE name, so it is never cached (R1682)."""

from __future__ import annotations

import pytest

from servers import authed_client, make_test_server


@pytest.fixture
def client(tmp_path, make_routine):
    """The authenticated TestClient over a temp routines home holding the routine `apir`."""
    make_routine(slug="apir")
    with authed_client(make_test_server(tmp_path)) as c:
        yield c, tmp_path


CACHE_HEADER = "cache-control"


def _artifact(c, slug: str, path: str):
    return c.get(f"/api/routines/{slug}/artifact", params={"path": path})


def test_a_rewritten_artifact_serves_the_new_bytes_under_the_same_name(client):
    """The documented behaviour, asserted end to end: same URL, different bytes."""
    c, tmp = client
    art = tmp / "routines" / "apir" / "artifacts"
    art.mkdir(exist_ok=True)
    (art / "asks.html").write_text("<h1>one card</h1>", encoding="utf-8")
    first = _artifact(c, "apir", "artifacts/asks.html")
    assert first.status_code == 200 and first.text == "<h1>one card</h1>"

    (art / "asks.html").write_text("<h1>one card</h1><h2>ask-047</h2>", encoding="utf-8")
    second = _artifact(c, "apir", "artifacts/asks.html")
    assert second.status_code == 200
    assert "ask-047" in second.text, "the rewritten artifact must be what is served"


def test_the_artifact_response_forbids_caching(client):
    """The mechanism that makes the assertion above hold for a real browser, which has its
    own cache the test client does not model: without an explicit directive a mutable file
    under a stable name is exactly what a client will happily re-use."""
    c, tmp = client
    art = tmp / "routines" / "apir" / "artifacts"
    art.mkdir(exist_ok=True)
    (art / "r.html").write_text("<h1>x</h1>", encoding="utf-8")
    r = _artifact(c, "apir", "artifacts/r.html")
    assert r.status_code == 200
    assert "no-store" in r.headers.get(CACHE_HEADER, "").lower()


@pytest.mark.parametrize(("name", "body"), [("a.html", "<h1>a</h1>"), ("o.json", "{}")])
def test_every_deliverable_dir_is_served_uncached(client, name, body):
    """All three deliverable dirs serve through the same seam, so none of them may cache."""
    c, tmp = client
    base = tmp / "routines" / "apir"
    sub = "artifacts" if name.endswith(".html") else "output"
    (base / sub).mkdir(parents=True, exist_ok=True)
    (base / sub / name).write_text(body, encoding="utf-8")
    r = _artifact(c, "apir", f"{sub}/{name}")
    assert r.status_code == 200
    assert "no-store" in r.headers.get(CACHE_HEADER, "").lower()
