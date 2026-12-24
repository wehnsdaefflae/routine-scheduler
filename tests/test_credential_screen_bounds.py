"""`GET /api/credential-screen` — WHICH PATHS may be screened at all (D296, option a)."""

from __future__ import annotations

import os

import pytest

from credscreenkit import (
    CENTRAL_VALUE,
    inside_root,
    screen_paths,
    seed_stores,
    seeded_client,
)
from rsched.web.system import api_credential_screen


@pytest.fixture
def stores(monkeypatch, tmp_path):
    return seed_stores(monkeypatch, tmp_path)


@pytest.fixture
def client(tmp_path, stores, make_routine):
    with seeded_client(tmp_path, make_routine) as c:
        yield c


@pytest.fixture
def inside(tmp_path):
    return inside_root(tmp_path)


def test_a_symlink_inside_the_roots_is_refused_rather_than_followed(client, inside):
    """O_NOFOLLOW on the final component. The target is INSIDE the roots on purpose: a link
    pointing OUT is already refused by containment, so only this case reaches the open flags —
    and a mirror would otherwise publish the link's target under the link's name.
    """
    (inside / "target.txt").write_text(CENTRAL_VALUE, encoding="utf-8")
    link = inside / "link.txt"
    link.symlink_to(inside / "target.txt")
    body = screen_paths(client, link).json()
    assert body["screened"] == []
    assert [r["code"] for r in body["refused"]] == ["symlink"], body


def test_a_symlink_out_of_the_roots_is_refused_by_containment(client, inside, tmp_path):
    """Containment is judged on the RESOLVED path, so a link cannot smuggle an outside target
    in — and the refusal says which bound stopped it, not merely that one did."""
    (tmp_path / "outside.txt").write_text(CENTRAL_VALUE, encoding="utf-8")
    link = inside / "escape.txt"
    link.symlink_to(tmp_path / "outside.txt")
    body = screen_paths(client, link).json()
    assert body["screened"] == []
    assert [r["code"] for r in body["refused"]] == ["outside-roots"], body


def test_a_path_outside_every_authorized_root_is_refused(client, tmp_path):
    """A screener with no business reading /etc has none reading anywhere else either."""
    outside = tmp_path / "elsewhere.txt"
    outside.write_text("x" * 20, encoding="utf-8")
    body = screen_paths(client, outside).json()
    assert body["screened"] == []
    assert [r["code"] for r in body["refused"]] == ["outside-roots"], body


def test_a_dotdot_path_cannot_climb_out_of_a_root(client, inside, tmp_path):
    """The same bound against the other spelling: `..` is resolved before containment is
    judged, so a path that merely STARTS inside a root does not pass."""
    (tmp_path / "climbed.txt").write_text("x" * 20, encoding="utf-8")
    body = screen_paths(client, inside / ".." / ".." / ".." / "climbed.txt").json()
    assert [r["code"] for r in body["refused"]] == ["outside-roots"], body


def test_a_relative_path_is_refused(client):
    body = screen_paths(client, "state/notes.md").json()
    assert [r["code"] for r in body["refused"]] == ["not-absolute"], body


def test_a_fifo_is_refused_instead_of_blocking_the_daemon(client, inside):
    """A screen that blocks forever on a pipe takes the daemon's thread with it. The type check
    is on the open descriptor, not on a prior stat."""
    fifo = inside / "pipe"
    os.mkfifo(fifo)
    body = screen_paths(client, fifo).json()
    assert body["screened"] == []
    assert [r["code"] for r in body["refused"]] == ["not-a-regular-file"], body


def test_a_call_over_the_query_byte_budget_is_refused_with_the_bound_that_stopped_it(
        client, inside):
    """F999: the list rides the query string, so the operative bound is BYTES. Over the budget
    this route answers its own 400 naming the bytes sent and telling the caller to batch on
    them — the failure a caller can act on, where the server's refusal of an over-long request
    line is an opaque 400 emitted before this route is reached at all."""
    # SIZED FROM MEASUREMENT, between the budget and what a client will even build: a 200-char
    # name costs about 313 query bytes once URL-encoded, so 180 of them is roughly 56 KiB —
    # over the 48 KiB budget and under the 64 KiB the HTTP client itself refuses to assemble.
    long_name = "x" * 200
    many = [inside / f"{long_name}-{i}.txt" for i in range(180)]
    r = screen_paths(client, *many)
    assert r.status_code == 400, r.text
    detail = r.json()["detail"]
    assert f"at most {api_credential_screen.MAX_QUERY_BYTES} query bytes" in detail, detail
    assert "batch on BYTES rather than on a path count" in detail, detail
    # The count bound did NOT stop it: this is the shape that used to fail opaquely — a list
    # well under MAX_PATHS whose paths are long enough to blow the request line.
    assert len(many) < api_credential_screen.MAX_PATHS
    assert "paths per call" not in detail, detail


def test_the_byte_budget_leaves_room_under_the_servers_own_request_line_limit(client, inside):
    """The fix is only honest if the budget is REACHABLE: a list this route admits must be one
    the server will actually deliver. The server refuses a request line over 65,536 bytes before
    authentication, so the budget has to leave room for the method, the path, the HTTP version
    and the headers that share that allowance — and a call at the budget must come back with a
    real answer rather than the opaque 400."""
    assert api_credential_screen.MAX_QUERY_BYTES < 65_536
    assert 65_536 - api_credential_screen.MAX_QUERY_BYTES >= 8 * 1024, \
        "too little headroom: a call this route admits could still be refused by the server"
    # A batch filling most of the budget is answered, not refused: the bound is usable.
    padded = "y" * 180
    paths = [inside / f"{padded}-{i}.txt" for i in range(120)]
    for p in paths:
        p.write_text(CENTRAL_VALUE, encoding="utf-8")
    r = screen_paths(client, *paths)
    assert r.status_code == 200, r.text
    sent = len(r.request.url.query)          # httpx hands the raw query back as bytes
    assert sent > api_credential_screen.MAX_QUERY_BYTES // 2, f"not a real test of the bound: {sent}"
    assert sent < api_credential_screen.MAX_QUERY_BYTES, f"over the budget, so not an admitted call: {sent}"
    assert len(r.json()["screened"]) == len(paths)


def test_a_count_over_the_path_bound_still_says_so_first(client, inside):
    """The count bound keeps its own clear refusal, and it is the CHEAP check: a list over it is
    rejected without measuring anything, and the caller is told which of the two bounds it hit.
    Without this, adding the byte budget could silently retire a bound the contract advertises."""
    r = screen_paths(client, *[inside / f"{i}.txt" for i in range(api_credential_screen.MAX_PATHS + 1)])
    assert r.status_code == 400, r.text
    detail = r.json()["detail"]
    assert f"at most {api_credential_screen.MAX_PATHS} paths per call" in detail, detail
