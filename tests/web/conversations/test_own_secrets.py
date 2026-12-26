"""A conversation's OWN secrets: written, listed by name, deleted, in the store its runs read."""

from __future__ import annotations

import pytest

from decision_builders import bare_conversation, conversation_server
from rsched.secrets import store as secrets
from servers import authed_client


@pytest.fixture(autouse=True)
def _store(monkeypatch, tmp_path):
    """Both scopes into tmp: scoped_path derives from secrets_path, so one patch moves both."""
    monkeypatch.setattr(secrets, "secrets_path", lambda: tmp_path / "store" / "secrets.env")


@pytest.fixture
def conv(tmp_path):
    server = conversation_server(tmp_path)
    slug = bare_conversation(server.conversations_home).name
    with authed_client(server) as c:
        yield c, slug


def test_a_conversation_round_trips_its_own_secret_and_never_echoes_the_value(conv):
    c, slug = conv
    assert c.put(f"/api/conversations/{slug}/secrets",
                 json={"key": "SFTP_PASS", "value": "hunter2"}).json()["keys"] == ["SFTP_PASS"]
    body = c.get(f"/api/conversations/{slug}/secrets").json()
    assert body["keys"] == ["SFTP_PASS"]
    assert "hunter2" not in c.get(f"/api/conversations/{slug}/secrets").text
    assert c.delete(f"/api/conversations/{slug}/secrets/SFTP_PASS").json()["keys"] == []
    assert c.delete(f"/api/conversations/{slug}/secrets/SFTP_PASS").status_code == 404


def test_it_is_the_store_the_engine_injects(conv):
    """What the route writes is what `secrets.load_routine_secrets(slug)` serves to the
    conversation's runs."""
    c, slug = conv
    c.put(f"/api/conversations/{slug}/secrets", json={"key": "TOKEN", "value": "t"})
    assert secrets.load_routine_secrets(slug) == {"TOKEN": "t"}
    assert secrets.scoped_path(slug).name == f"{slug}.env"


def test_shadowing_is_reported_the_way_the_routine_side_reports_it(conv):
    c, slug = conv
    secrets.set_secret("SFTP_USER", "shared")
    c.put(f"/api/conversations/{slug}/secrets", json={"key": "SFTP_USER", "value": "mine"})
    c.put(f"/api/conversations/{slug}/secrets", json={"key": "OWN_ONLY", "value": "y"})
    body = c.get(f"/api/conversations/{slug}/secrets").json()
    assert body["shadowing"] == ["SFTP_USER"]
    assert body["keys"] == ["OWN_ONLY", "SFTP_USER"]


def test_an_unknown_conversation_cannot_create_an_orphan_credentials_file(conv):
    """A typo'd slug must 404 rather than write `secrets.d/<typo>.env` full of credentials."""
    c, _ = conv
    assert c.put("/api/conversations/c-does-not-exist/secrets",
                 json={"key": "A", "value": "1"}).status_code == 404
    assert not secrets.scoped_path("c-does-not-exist").exists()


def test_a_routine_slug_is_not_reachable_through_the_conversation_route(conv, make_routine):
    """The route resolves in the conversations home alone, so it cannot write a routine's store."""
    c, _ = conv
    make_routine("apir")
    assert c.put("/api/conversations/apir/secrets",
                 json={"key": "A", "value": "1"}).status_code == 404


def test_an_invalid_var_name_is_refused(conv):
    c, slug = conv
    r = c.put(f"/api/conversations/{slug}/secrets", json={"key": "not a var", "value": "v"})
    assert r.status_code == 400
