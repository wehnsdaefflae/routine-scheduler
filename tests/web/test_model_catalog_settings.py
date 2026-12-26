"""The two catalogs of the Settings page, endpoints and the models bound to them: what a save keeps,
what it refuses rather than leave the instance pointing at nothing, and that no key ever comes back.
"""

from __future__ import annotations

import pytest
import yaml

from rsched.config import DEFAULT_MODEL_MAX_TOKENS
from rsched.core.paths import atomic_write_json
from rsched.secrets import store as secrets

DUMMY = {"name": "dummy", "kind": "openai", "base_url": "http://x/v1"}
ENDPOINTS, MODELS = "/api/settings/endpoints", "/api/settings/models"


@pytest.fixture
def client(api_client):
    """The client of an instance with the endpoint `dummy` and its one model `m`, the system model."""
    return api_client[0]


def _stored(client) -> dict:
    """The instance's config.yaml as it stands."""
    home = client.app.state.server.routines_home.parent
    return yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8"))


def _endpoint(client, name="dummy") -> dict:
    return next(e for e in client.get(ENDPOINTS).json()["endpoints"] if e["name"] == name)


def _model(client, name) -> dict:
    return next(m for m in client.get(MODELS).json()["models"] if m["name"] == name)


def _save_model(client, name, **fields) -> None:
    r = client.post(MODELS, json={"name": name, "endpoint": "dummy", "model": f"{name}-id",
                                  **fields})
    assert r.status_code == 200, r.text


# ---- endpoints ----------------------------------------------------------------------------

def test_an_endpoint_is_added_listed_and_deleted(client):
    r = client.post(ENDPOINTS, json={"name": "vllm", "kind": "openai", "schema_mode": "none",
                                     "base_url": "http://10.0.0.5:8000/v1",
                                     "context_tokens": 60000})
    assert r.status_code == 200, r.text
    assert _stored(client)["endpoints"]["vllm"]["base_url"] == "http://10.0.0.5:8000/v1"
    assert _endpoint(client, "vllm")["context_tokens"] == 60000
    assert client.delete(f"{ENDPOINTS}/vllm").status_code == 200
    assert client.delete(f"{ENDPOINTS}/vllm").status_code == 404


@pytest.mark.parametrize(("body", "status"), [
    ({"kind": "agent-sdk"}, 400), ({"kind": "claude-cli"}, 400),
    ({"schema_mode": "strict-please"}, 422),
    ({"kind": "anthropic", "tool_choice": "sometimes"}, 422)])
def test_an_endpoint_the_loader_cannot_load_is_not_saved(client, body, status):
    """The loader would revert the value quietly behind an `ok: true`; and an agent of its own is
    no transport."""
    before = _stored(client)
    assert client.put(f"{ENDPOINTS}/dummy", json={**DUMMY, **body}).status_code == status
    assert _stored(client) == before


@pytest.mark.parametrize(("field", "value", "kind"), [
    ("extra_body", {"provider": {"ignore": ["foo"]}}, "openai"),
    ("tool_choice", "forced", "anthropic")])
def test_a_field_the_editor_has_no_control_for_survives_its_saves(client, field, value, kind):
    """An editor that never shows the field would otherwise reset it with every save."""
    spec = {"name": "e", "kind": kind, "base_url": "http://x/v1"}
    client.put(f"{ENDPOINTS}/e", json={**spec, field: value})
    assert _endpoint(client, "e")[field] == value
    client.put(f"{ENDPOINTS}/e", json={**spec, "base_url": "http://y/v1"})
    stored = _stored(client)["endpoints"]["e"]
    assert (stored["base_url"], stored[field]) == ("http://y/v1", value)


def test_the_extra_body_is_cleared_by_an_empty_one(client):
    client.put(f"{ENDPOINTS}/dummy", json={**DUMMY, "extra_body": {"provider": {}}})
    client.put(f"{ENDPOINTS}/dummy", json={**DUMMY, "extra_body": {}})
    assert _stored(client)["endpoints"]["dummy"]["extra_body"] == {}


def test_the_card_names_the_source_of_the_live_key_and_never_the_key(client):
    """An inline key hides a stored secret, which looks like a secret that is not being used. No
    key at all is legitimate for a local backend."""
    assert _endpoint(client)["key_source"] == {"source": "none", "var": "OPENAI_API_KEY",
                                               "keyless_ok": True}
    secrets.set_secret("OPENAI_API_KEY", "sk-stored")
    assert _endpoint(client)["key_source"] == {"source": "secret", "var": "OPENAI_API_KEY"}
    client.put(f"{ENDPOINTS}/dummy", json={**DUMMY, "api_key": "sk-inline"})
    assert _stored(client)["endpoints"]["dummy"]["api_key"] == "sk-inline"
    listing = client.get(ENDPOINTS)
    row = _endpoint(client)
    assert row["has_inline_key"] is True and "api_key" not in row
    assert (row["key_source"]["source"], row["key_source"]["shadowed_secret"]) == ("inline", True)
    assert "sk-inline" not in listing.text and "sk-stored" not in listing.text


# ---- models -------------------------------------------------------------------------------

def test_a_model_is_saved_with_what_it_sets_and_shown_with_what_it_inherits(client):
    """A field no model has is stored nowhere."""
    listing = client.get(ENDPOINTS).json()
    assert [m["name"] for m in listing["models"]] == ["m"]
    assert listing["system_model"] == "m"
    _save_model(client, "big", multimodal=True, context_tokens=512_000, effort="high")
    assert _stored(client)["models"]["big"] == {
        "endpoint": "dummy", "model": "big-id", "multimodal": True, "context_tokens": 512_000}
    big = _model(client, "big")
    assert (big["multimodal_effective"], big["context_effective"]) == (True, 512_000)
    _save_model(client, "plain")
    plain = _model(client, "plain")
    assert (plain["multimodal"], plain["multimodal_effective"]) == (None, False)
    assert client.delete(f"{MODELS}/big").status_code == 200
    assert "big" not in _stored(client)["models"]


@pytest.mark.parametrize("bad", [{"endpoint": "ghost"}, {"fallbacks": ["ghost"]},
                                 {"fallbacks": ["a"]}])
def test_a_model_bound_to_nothing_or_falling_back_to_itself_is_refused(client, bad):
    r = client.post(MODELS, json={"name": "a", "endpoint": "dummy", "model": "a-id", **bad})
    assert r.status_code == 400
    assert "a" not in _stored(client)["models"]


def test_what_is_still_used_cannot_be_deleted(client):
    """The instance runs on its system model, that model on its endpoint, and a chain on every
    model it names; each frees up once the use is taken away."""
    _save_model(client, "b")
    _save_model(client, "a", fallbacks=["b"])
    assert _model(client, "a")["fallbacks"] == ["b"]
    assert client.put("/api/settings/system-model", json={"name": "a"}).status_code == 200
    for used in (f"{MODELS}/a", f"{MODELS}/b", f"{ENDPOINTS}/dummy"):
        assert client.delete(used).status_code == 400, used
    assert client.get("/api/status").json()["llm_ready"] is True
    _save_model(client, "a")
    assert "fallbacks" not in _stored(client)["models"]["a"]
    client.put("/api/settings/system-model", json={"name": "m"})
    for freed in ("b", "a"):
        assert client.delete(f"{MODELS}/{freed}").status_code == 200, freed
    assert client.get("/api/status").json()["llm_ready"] is True


@pytest.mark.parametrize(("fields", "warned"), [
    ({"max_tokens": 32_000, "context_tokens": 400_000}, None),
    ({"max_tokens": 2000}, "implausibly low"),
    ({"max_tokens": 150_000, "context_tokens": 100_000}, "exceeds"),
    ({"max_tokens": 50_000}, "exceeds"),
    ({}, "no provider limit found")])
def test_an_output_cap_that_cannot_be_right_is_flagged(client, fields, warned):
    """Flagged or not, a cap that is set is the one in force."""
    _save_model(client, "a", **fields)
    row = _model(client, "a")
    warning = row["max_tokens_warning"]
    assert row["max_tokens_effective"] == fields.get("max_tokens", DEFAULT_MODEL_MAX_TOKENS)
    assert warning is None if warned is None else warned in warning


def test_a_model_without_a_cap_inherits_its_endpoints(client):
    client.put(f"{ENDPOINTS}/dummy", json={**DUMMY, "max_tokens": 8192})
    row = _model(client, "m")
    assert (row["max_tokens_effective"], row["max_tokens_warning"]) == (8192, None)


def test_a_missing_limit_says_whether_the_id_or_the_provider_is_the_cause(client):
    """A gateway may serve a model and publish no figures for it: only a hand value settles that,
    and nobody should hunt for a typo."""
    atomic_write_json(client.app.state.server.routines_home / ".control" / "model-limits.json", {
        "fetched": "2026-09-10T00:00:00+00:00", "served": {"dummy": ["astra-id"]}})
    _save_model(client, "astra")
    row = _model(client, "astra")
    assert row["served"] is True
    assert "publishes no output limit" in row["max_tokens_warning"]
    _save_model(client, "astra", model="astraa-id")
    row = _model(client, "astra")
    assert row["served"] is False
    assert "does not list a model id" in row["max_tokens_warning"]
    _save_model(client, "astra", max_tokens=8192)
    assert _model(client, "astra")["max_tokens_warning"] is None
