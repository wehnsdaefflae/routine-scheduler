"""The three states of an endpoint save's `api_key`, and the refusal of a save that would leave
the endpoint with no credential at all."""

from __future__ import annotations

import yaml

from rsched.web.settings.endpoints import EndpointBody

#: Obvious non-credentials. No real key value appears in this suite.
INLINE = "sk-d208-inline-not-a-real-key"
STORED = "sk-d208-stored-not-a-real-key"


def _stored(tmp_path, name: str = "dummy") -> dict:
    raw = yaml.safe_load((tmp_path / "config.yaml").read_text(encoding="utf-8"))
    return raw["endpoints"][name]


def _view(c, name: str = "dummy") -> dict:
    return next(e for e in c.get("/api/settings/endpoints").json()["endpoints"]
                if e["name"] == name)


def _put(c, body: dict, name: str = "dummy"):
    return c.put(f"/api/settings/endpoints/{name}", json=body)


def _body(**over) -> dict:
    """The editor's own save shape: identity, kind, base_url — plus whatever the case sets."""
    return {"name": "dummy", "kind": "openai", "base_url": "http://x/v1", **over}


def _seed_inline_key(c) -> None:
    assert _put(c, _body(api_key=INLINE)).status_code == 200


def _seed_store(c, key: str = "OPENAI_API_KEY") -> None:
    """A value under the endpoint's key_var, so the Secrets rung resolves once the inline key
    is gone — the `nano gpt` shape the clear exists for."""
    assert c.put("/api/settings/secrets", json={"key": key, "value": STORED}).status_code == 200


# ---- the three states of the key field ---------------------------------------------------

def test_an_absent_api_key_keeps_the_stored_inline_key(api_client):
    """The editor's edit of other fields sends no `api_key`."""
    c, tmp = api_client
    _seed_inline_key(c)
    assert _put(c, _body(base_url="http://y/v1")).status_code == 200
    assert _stored(tmp)["api_key"] == INLINE
    assert _view(c)["has_inline_key"] is True


def test_a_blank_api_key_keeps_the_stored_inline_key(api_client):
    """An empty field means the key was not retyped, never that it should go."""
    c, tmp = api_client
    _seed_inline_key(c)
    assert _put(c, _body(base_url="http://y/v1", api_key="")).status_code == 200
    assert _stored(tmp)["api_key"] == INLINE
    assert _view(c)["has_inline_key"] is True


def test_an_explicit_null_clears_the_stored_inline_key(api_client):
    """The live ServerConfig is mirrored too, so the card stops claiming a key without a restart."""
    c, tmp = api_client
    _seed_store(c)
    _seed_inline_key(c)
    assert _view(c)["key_source"]["shadowed_secret"] is True      # inline hides the secret
    r = _put(c, _body(api_key=None))
    assert r.status_code == 200, r.text
    assert "api_key" not in _stored(tmp)
    view = _view(c)
    assert view["has_inline_key"] is False
    assert view["key_source"] == {"source": "secret", "var": "OPENAI_API_KEY"}


def test_the_null_survives_a_save_that_also_changes_another_field(api_client):
    """The null is not a special case of a payload of its own."""
    c, tmp = api_client
    _seed_store(c)
    _seed_inline_key(c)
    assert _put(c, _body(base_url="http://z/v1", api_key=None)).status_code == 200
    stored = _stored(tmp)
    assert "api_key" not in stored
    assert stored["base_url"] == "http://z/v1"


def test_the_body_tells_an_absent_key_from_an_explicit_null():
    """`model_dump()` alone cannot tell them apart, so the handler reads `model_fields_set`."""
    absent = EndpointBody(name="e", kind="openai")
    blank = EndpointBody(name="e", kind="openai", api_key="")
    null = EndpointBody(name="e", kind="openai", api_key=None)
    assert "api_key" not in absent.model_fields_set
    assert "api_key" in blank.model_fields_set and blank.api_key == ""
    assert "api_key" in null.model_fields_set and null.api_key is None
    # what the value-filtering serialisations do with all three — identical, hence the above
    assert null.model_dump(exclude_none=True).get("api_key", "<gone>") == "<gone>"
    assert absent.model_dump()["api_key"] == blank.model_dump()["api_key"] == ""


# ---- the refusal, and the shape it must not strand ---------------------------------------

def test_clearing_the_only_credential_is_refused(api_client):
    """With its key_var in nobody's store, the null would leave the endpoint dead, and every
    routine riding it."""
    c, tmp = api_client
    _seed_inline_key(c)                      # no OPENAI_API_KEY in the store this time
    before = (tmp / "config.yaml").read_text(encoding="utf-8")
    r = _put(c, _body(api_key=None))
    assert r.status_code == 400, r.text
    assert "no credential" in r.text
    assert "OPENAI_API_KEY" in r.text                     # names what to provision
    assert INLINE not in r.text                           # never the value
    assert (tmp / "config.yaml").read_text(encoding="utf-8") == before
    assert _stored(tmp)["api_key"] == INLINE


def test_an_endpoint_with_an_inline_key_and_no_stored_secret_still_saves(api_client):
    """The refusal reads the resulting state, not the key_var alone, or this endpoint could not
    be edited."""
    c, tmp = api_client
    assert _put(c, {"name": "metered", "kind": "anthropic", "base_url": "http://a/v1",
                    "api_key": INLINE}, "metered").status_code == 200
    assert _view(c, "metered")["key_source"] == {"source": "inline", "var": "ANTHROPIC_API_KEY",
                                                 "shadowed_secret": False}
    r = _put(c, {"name": "metered", "kind": "anthropic", "base_url": "http://b/v1",
                 "key_var": "ANTHROPIC_API_KEY"}, "metered")
    assert r.status_code == 200, r.text
    assert _stored(tmp, "metered")["api_key"] == INLINE
    assert _stored(tmp, "metered")["base_url"] == "http://b/v1"


def test_pointing_an_endpoint_at_a_secret_nobody_holds_is_refused(api_client):
    """The save that creates the state is the one refused."""
    c, tmp = api_client
    before = (tmp / "config.yaml").read_text(encoding="utf-8")
    r = _put(c, _body(key_var="D208_KEY_NOBODY_HOLDS"))
    assert r.status_code == 400, r.text
    assert "D208_KEY_NOBODY_HOLDS" in r.text
    assert (tmp / "config.yaml").read_text(encoding="utf-8") == before
    # provision it and the same save goes through
    _seed_store(c, "D208_KEY_NOBODY_HOLDS")
    assert _put(c, _body(key_var="D208_KEY_NOBODY_HOLDS")).status_code == 200
    assert _view(c)["key_source"] == {"source": "secret", "var": "D208_KEY_NOBODY_HOLDS"}


def test_switching_kind_onto_a_key_var_nobody_holds_is_refused(api_client):
    """A kind switch moves the DEFAULT key_var, so an endpoint on a stored secret can be stranded
    with no credential field touched."""
    c, tmp = api_client
    _seed_store(c)                                    # OPENAI_API_KEY only
    assert _put(c, _body()).status_code == 200
    assert _view(c)["key_source"] == {"source": "secret", "var": "OPENAI_API_KEY"}
    r = _put(c, {"name": "dummy", "kind": "anthropic", "base_url": "http://x/v1"})
    assert r.status_code == 400, r.text
    assert "ANTHROPIC_API_KEY" in r.text
    assert _stored(tmp)["kind"] == "openai"
    # with that secret provisioned too, the same switch goes through
    _seed_store(c, "ANTHROPIC_API_KEY")
    assert _put(c, {"name": "dummy", "kind": "anthropic",
                    "base_url": "http://x/v1"}).status_code == 200
    assert _stored(tmp)["kind"] == "anthropic"


def test_a_keyless_local_backend_still_saves(api_client):
    """Ollama and vLLM run keyless on purpose, and the editor resends the default key_var it was
    handed."""
    c, tmp = api_client
    assert _view(c)["key_source"]["keyless_ok"] is True       # the fixture's dummy endpoint
    r = _put(c, _body(base_url="http://127.0.0.1:11434/v1", key_var="OPENAI_API_KEY"))
    assert r.status_code == 200, r.text
    assert _stored(tmp)["base_url"] == "http://127.0.0.1:11434/v1"
    assert "api_key" not in _stored(tmp)


def test_a_new_endpoint_may_be_added_before_its_credential_exists(api_client):
    """The documented order is the endpoint first and its key afterwards."""
    c, _tmp = api_client
    r = c.post("/api/settings/endpoints", json={"name": "vllm", "kind": "openai",
                                                "base_url": "http://10.0.0.5:8000/v1"})
    assert r.status_code == 200, r.text
    assert _view(c, "vllm")["key_source"]["source"] == "none"


# ---- the other fields a save may clear --------------------------------------------------------

def test_a_blanked_limit_or_env_file_is_cleared_and_an_unsent_one_kept(api_client, tmp_path):
    """The editor sends every field it shows, blank when emptied; the key row sends only the
    credential fields, and must not drop the rest."""
    c, tmp = api_client
    env = tmp_path / "keys.env"
    env.write_text(f"OPENAI_API_KEY={STORED}\n", encoding="utf-8")
    fields = {"temperature": 0.2, "max_tokens": 900, "key_env_file": str(env)}
    assert _put(c, _body(api_key=INLINE, **fields)).status_code == 200
    assert _put(c, _body()).status_code == 200                            # nothing sent
    assert {k: _stored(tmp)[k] for k in fields} == fields
    r = _put(c, _body(temperature=None, max_tokens=None, key_env_file=""))
    assert r.status_code == 200, r.text
    assert not set(fields) & set(_stored(tmp))


def test_clearing_the_env_file_that_holds_the_only_key_is_refused(api_client, tmp_path):
    c, tmp = api_client
    env = tmp_path / "keys.env"
    env.write_text(f"OPENAI_API_KEY={STORED}\n", encoding="utf-8")
    assert _put(c, _body(key_env_file=str(env))).status_code == 200
    assert _put(c, _body(key_env_file="")).status_code == 400
    assert _stored(tmp)["key_env_file"] == str(env)
