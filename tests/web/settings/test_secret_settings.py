"""The central secrets as the Settings page sees them: names and never a value, which of them the
library's utils need, and where a stored value goes.
"""

from __future__ import annotations

import pytest

from helpers import write_util
from rsched.config import EndpointConfig
from rsched.endpoints import make_endpoint
from rsched.execution import childenv
from rsched.secrets import store as secrets

URL = "/api/settings/secrets"


def test_a_secret_is_written_through_the_page_and_read_by_the_engine_alone(api_client):
    client, _ = api_client
    assert client.get(URL).json()["keys"] == []
    assert client.put(URL, json={"key": "FOO_TOKEN", "value": "abc123"}).status_code == 200
    listing = client.get(URL)
    assert listing.json()["keys"] == ["FOO_TOKEN"] and "abc123" not in listing.text
    assert secrets.load_secrets()["FOO_TOKEN"] == "abc123"
    assert client.put(URL, json={"key": "bad key", "value": "x"}).status_code == 400
    assert client.delete(f"{URL}/FOO_TOKEN").status_code == 200
    assert secrets.load_secrets() == {}
    assert client.delete(f"{URL}/FOO_TOKEN").status_code == 404


def test_the_page_lists_what_the_utils_need_and_a_person_can_set(api_client):
    """A connection's token is injected by the engine, so nobody is asked for it. The util's own
    words come along, since they say what the value looks like."""
    client, _ = api_client
    write_util(client.app.state.server, "connu",
               secrets="NOTION_ACCESS_TOKEN, NOTION_TOKEN, FTP_SOURCES")
    needed = {row["key"]: row for row in client.get(URL).json()["needed"]}
    assert set(needed) == {"NOTION_TOKEN", "FTP_SOURCES"}
    assert needed["FTP_SOURCES"]["doc"] and "connu" in needed["FTP_SOURCES"]["usage"]


def test_a_secret_the_daemons_environment_holds_reads_as_set(api_client, monkeypatch):
    """A declaring util receives it from there, so "missing" would be false."""
    client, _ = api_client
    write_util(client.app.state.server, "envu", secrets="WEBAUTHSOURCES")

    def is_set() -> bool:
        [row] = client.get(URL).json()["needed"]
        return row["set"]

    assert is_set() is False
    monkeypatch.setenv("WEBAUTHSOURCES", "provisioned-in-env")
    assert is_set() is True
    assert "provisioned-in-env" not in client.get(URL).text


@pytest.mark.parametrize("declared", ["FOO_TOKEN", "(none)"])
def test_a_util_receives_the_secrets_it_declares_and_never_a_model_key(api_client, declared):
    client, _ = api_client
    for key in ("FOO_TOKEN", "BAR_TOKEN", "OPENROUTER_KEY"):
        secrets.set_secret(key, f"value-of-{key}")
    server = client.app.state.server
    write_util(server, "declarer", secrets=declared)
    env = childenv.util_env(server.libraries_home, "declarer")
    received = {k for k, v in env.items() if v.startswith("value-of-")}
    assert received == ({"FOO_TOKEN"} if declared == "FOO_TOKEN" else set())
    endpoint = make_endpoint(EndpointConfig(name="or", kind="openai", key_var="OPENROUTER_KEY"))
    assert endpoint.resolve_key() == "value-of-OPENROUTER_KEY"


def test_a_key_set_on_the_endpoint_itself_wins_over_a_file_that_is_missing():
    endpoint = make_endpoint(EndpointConfig(name="x", kind="openai", api_key="inline-123",
                                            key_env_file="/nonexistent.env", key_var="K"))
    assert endpoint.resolve_key() == "inline-123"
