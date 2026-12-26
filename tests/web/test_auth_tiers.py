"""The two bearer tiers: how a request's credential is read, what the routine tier is refused and
how the refusal says so, and where a run's own token comes from. Which route takes which
credential is `test_route_access.py`'s table.
"""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from rsched.config import ServerConfig, first_boot
from rsched.core import paths
from rsched.engine.actions.exec_env import extra_secrets
from rsched.execution.childenv import scoped_env
from rsched.web.app import create_app
from rsched.web.auth import (
    ROUTINE_TOKEN_DENIED_READS,
    ROUTINE_TOKEN_MUTATIONS,
    _in_subtree,
    _routine_token_allowed,
)
from servers import TEST_TOKEN, make_test_server

OPERATOR = {"Authorization": f"Bearer {TEST_TOKEN}"}
ROUTINE = {"Authorization": "Bearer routine-tok"}


@pytest.fixture
def client(tmp_path, make_routine):
    """The app with both tiers configured and a routine `tiered`; it sends no credential itself."""
    make_routine(slug="tiered")
    server = make_test_server(tmp_path, routine_token="routine-tok")
    with TestClient(create_app(server, with_scheduler=False)) as c:
        yield c


def test_only_a_whole_bearer_header_is_a_credential(client):
    """A bearer in the query string would lie in every access log."""
    for headers in ({}, {"Authorization": "Bearer nope"}, {"Authorization": TEST_TOKEN},
                    {"Authorization": "Bearer "}):
        assert client.get("/api/routines", headers=headers).status_code == 401
    assert client.get(f"/api/routines?token={TEST_TOKEN}").status_code == 401
    assert client.get("/api/routines", headers=OPERATOR).status_code == 200


def test_no_mutation_is_open_to_the_routine_tier(client):
    """A new endpoint is born sealed; opening one is an allowlist entry with its reason."""
    assert ROUTINE_TOKEN_MUTATIONS == ()
    assert not _routine_token_allowed("POST", "/api/anything")
    for headers, status in ((ROUTINE, 403), (OPERATOR, 200)):
        assert client.patch("/api/routines/tiered", json={"description": "x"},
                            headers=headers).status_code == status


@pytest.mark.parametrize("path", ["/api/fs/list?path={dir}", "/api/settings/secrets",
                                  "/api/debug/slow", "/api/debug/threads", "/api/search?q=token"])
def test_a_read_that_defeats_the_sandbox_is_the_operators(client, tmp_path, path):
    """`{dir}` is the test's own directory: inside a jail, listing `/` is refused by the kernel and
    would read as a tier refusal."""
    url = path.format(dir=tmp_path)
    assert client.get(url, headers=ROUTINE).status_code == 403
    assert client.get(url, headers=OPERATOR).status_code == 200


def test_the_reads_a_run_makes_every_day_still_answer(client):
    for path in ("/api/routines", "/api/routines/tiered", "/api/status", "/api/items",
                 "/api/questions", "/api/runs", "/api/stats"):
        assert client.get(path, headers=ROUTINE).status_code == 200, path


def test_a_refusal_names_the_way_a_run_does_have(client):
    """A run told only "forbidden" gives an approved piece of work up or proposes a second route."""
    r = client.delete("/api/routines/tiered/reminders/rem-20260101-000000-1", headers=ROUTINE)
    assert r.status_code == 403
    assert 'error="insufficient_scope"' in r.headers["www-authenticate"]
    for way in ("config_patch", "read_file", "`remind` side field", "cross-routine search"):
        assert way in r.json()["detail"]
    # the operator's click on the same route reaches the handler
    assert client.delete("/api/routines/tiered/reminders/rem-20260101-000000-1",
                         headers=OPERATOR).status_code == 404


def test_a_pattern_covers_whole_segments_and_a_star_exactly_one():
    """A bare prefix would close `/api/fsomething` with `/api/fs`, or open what lies beside it."""
    secrets = "/api/routines/*/secrets"
    assert {"/api/fs", secrets} <= set(ROUTINE_TOKEN_DENIED_READS)
    for path, pattern, covered in [
            ("/api/fs", "/api/fs", True), ("/api/fs/list", "/api/fs", True),
            ("/api/fsomething", "/api/fs", False),
            ("/api/routines/alpha/secrets", secrets, True),
            ("/api/routines/alpha/secrets/SFTP_USER", secrets, True),
            ("/api/routines/alpha", secrets, False),
            ("/api/routines/alpha/secretsx", secrets, False),
            ("/api/routines/secrets", secrets, False)]:
        assert _in_subtree(path, pattern) is covered, (path, pattern)


@pytest.mark.parametrize("encoded", ["%3F", "%23"])
def test_the_tier_judges_the_path_the_router_dispatches(client, encoded):
    """An encoded `?` or `#` decodes into the path. Judged by a re-parsed URL, the path would end
    there: the router would list the host while the tier saw a harmless `/api`."""
    assert client.get(f"/api/routines/a{encoded}b/secrets", headers=ROUTINE).status_code == 403


def test_a_stream_ticket_opens_no_http_route(client):
    """A ticket rides a URL, so it may stand in for the bearer nowhere: not on the stream's own
    path, and not on a path that decodes to look like it."""
    for method, path in [("GET", "/api/routines"), ("POST", "/api/settings/restart"),
                         ("GET", "/api/runs/ghost:00000000-000000/transcript"),
                         ("GET", "/api/runs/events%3Fx/transcript"),
                         ("GET", "/api/runs/events%23x/transcript")]:
        minted = client.post("/api/stream-ticket", headers=OPERATOR).json()
        assert minted["ttl"] == 60
        r = client.request(method, f"{path}?ticket={minted['ticket']}")
        assert r.status_code == 401, (path, r.text)


def test_two_mints_purging_one_expired_ticket_do_not_collide(client):
    """Every tab reconnects at once after a restart, and each mint purges on its own thread. The
    store below loses its expired entries the moment it is listed: the other mint winning."""
    class RacingStore(dict):
        def items(self):
            listed = list(super().items())
            for key, expiry in listed:
                if expiry < time.monotonic():
                    super().pop(key, None)
            return listed

    for store in (RacingStore({"expired": 0.0}), {"expired": 0.0}):
        client.app.state.stream_tickets = store
        assert client.post("/api/stream-ticket", headers=OPERATOR).status_code == 200
        assert "expired" not in store and len(store) == 1


def test_first_boot_writes_both_tokens_and_a_later_one_adds_only_what_is_missing(tmp_path,
                                                                               monkeypatch):
    config = tmp_path / "cfg" / "config.yaml"
    monkeypatch.setattr(paths, "config_file", lambda: config)
    monkeypatch.setattr(first_boot, "config_file", lambda: config)

    def tokens() -> dict:
        return dict(line.split(": ", 1) for line in config.read_text().splitlines()
                    if line.startswith(("token:", "routine_token:")))

    assert first_boot.ensure_config() is True
    fresh = tokens()
    assert set(fresh) == {"token", "routine_token"} and fresh["token"] != fresh["routine_token"]
    config.write_text('token: "old-primary"\n', encoding="utf-8")
    assert first_boot.ensure_config() is False
    assert tokens()["token"] == '"old-primary"' and tokens()["routine_token"]
    settled = config.read_text()
    assert first_boot.ensure_config() is False
    assert config.read_text() == settled


def test_a_util_is_handed_the_routine_token_and_never_a_stored_one(monkeypatch):
    """The name is reserved: a store entry called RSCHED_API_TOKEN would hand a util the primary
    token, also while the tier is off."""
    monkeypatch.setattr("rsched.secrets.store.load_secrets",
                        lambda: {"RSCHED_API_TOKEN": "the-primary-console-token"})
    for token in ("routine-tok", ""):
        ctx = SimpleNamespace(
            server=ServerConfig(routine_token=token), granted_now=set(), grant_args={},
            routine=SimpleNamespace(slug="tiered", connections={}, machines=[], models={}))
        assert scoped_env({"RSCHED_API_TOKEN"}, extra_secrets(ctx))["RSCHED_API_TOKEN"] == token
