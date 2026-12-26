"""The provider registry: what the connect flow and the refresh pass key off, and the names under
which a provider's app credentials and tokens live in the central Secrets store."""

from __future__ import annotations

from rsched.connections import providers
from rsched.secrets import store as secrets


def test_notion_provider_shape():
    p = providers.get_provider("notion")
    assert p is not None
    assert p.uses_pkce is True
    assert p.expiring is False          # long-lived bearer → the refresh manager skips it
    assert p.authorize_url.startswith("https://api.notion.com/")
    assert p.token_url.startswith("https://api.notion.com/")


def test_registry_ids_and_unknown():
    ids = providers.provider_ids()
    assert "notion" in ids and ids == sorted(ids)
    assert providers.get_provider("does-not-exist") is None


def test_client_creds_from_secrets():
    assert providers.client_creds("notion") is None            # unset → None
    secrets.set_secret("NOTION_OAUTH_CLIENT_ID", "cid-123")
    creds = providers.client_creds("notion")
    assert creds is not None
    assert creds.client_id == "cid-123"
    assert creds.client_secret == ""                           # PKCE client, secret optional
    secrets.set_secret("NOTION_OAUTH_CLIENT_SECRET", "shh")
    later = providers.client_creds("notion")
    assert later is not None and later.client_secret == "shh"


def test_creds_secret_keys():
    assert providers.creds_secret_keys("notion") == (
        "NOTION_OAUTH_CLIENT_ID", "NOTION_OAUTH_CLIENT_SECRET")


def test_connection_token_vars():
    assert providers.access_token_var("notion") == "NOTION_ACCESS_TOKEN"
    every = providers.connection_token_vars()
    assert "NOTION_ACCESS_TOKEN" in every
    assert every == {f"{pid.upper()}_ACCESS_TOKEN" for pid in providers.provider_ids()}


def test_the_app_credentials_are_read_through_the_store_module(monkeypatch):
    """A name bound at import would escape a test's patch of the store and read the real one."""
    monkeypatch.setattr("rsched.secrets.store.load_secrets",
                        lambda: {"GOOGLE_OAUTH_CLIENT_ID": "cid", "GOOGLE_OAUTH_SCOPES": "a,b"})
    creds = providers.client_creds("google")
    assert creds is not None and creds.client_id == "cid"
    assert providers.authorize_scopes("google") == "a b"
