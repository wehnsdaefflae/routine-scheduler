"""What a role or a catalog name resolves to: its endpoint, its model, the attributes it inherits, the
key behind it, and the whole chain of fallbacks it declares.
"""

from __future__ import annotations

import pytest

from failover_builders import catalog_server
from rsched.config import (
    DEFAULT_MODEL_MAX_TOKENS,
    EndpointConfig,
    ModelConfig,
    ServerConfig,
)
from rsched.endpoints import EndpointRegistry, failover, make_endpoint
from rsched.endpoints.base import EndpointError
from rsched.endpoints.credentials import api_key_source
from rsched.endpoints.wire.anthropic_api import AnthropicEndpoint
from rsched.endpoints.wire.openai_compat import OpenAICompatEndpoint


def test_make_endpoint_kinds():
    assert isinstance(make_endpoint(EndpointConfig(name="a", kind="openai", base_url="x")),
                      OpenAICompatEndpoint)
    assert isinstance(make_endpoint(EndpointConfig(name="b", kind="anthropic")), AnthropicEndpoint)


def test_a_role_resolves_to_its_own_model_or_the_system_one():
    server = ServerConfig()
    server.endpoints = {"e1": EndpointConfig(name="e1", kind="openai", base_url="http://x",
                                             context_tokens=250_000)}
    server.models = {
        "sys": ModelConfig(name="sys", endpoint="e1", model="sys-id"),
        "override": ModelConfig(name="override", endpoint="e1", model="override-id",
                                multimodal=True, context_tokens=500_000),
    }
    server.system_model = "sys"
    reg = EndpointRegistry(server)
    # a role the routine didn't set falls back to system_model (by name)
    _, ref = reg.for_model("main", {}, {})
    assert ref.model == "sys-id" and ref.name == "sys"
    # resolved attrs inherit the endpoint defaults (openai → text-only; endpoint's window)
    assert ref.multimodal is False and ref.context_tokens == 250_000
    # a routine's own model (by catalog name) wins, carrying its per-model attrs
    _, ref = reg.for_model("main", {"main": "override"}, {})
    assert ref.model == "override-id" and ref.multimodal is True and ref.context_tokens == 500_000
    # for_system returns the system_model
    _, sref = reg.for_system()
    assert sref.model == "sys-id"
    # no system_model + no routine model → error; unknown catalog name → error; unknown endpoint → error
    with pytest.raises(EndpointError):
        EndpointRegistry(ServerConfig()).for_model("main", {}, {})
    with pytest.raises(EndpointError):
        reg.resolve("ghost")
    with pytest.raises(EndpointError):
        reg.get("nope")


def test_the_uncensored_role_never_falls_back_to_the_system_model():
    server = ServerConfig()
    server.endpoints = {"e1": EndpointConfig(name="e1", kind="openai", base_url="http://x")}
    server.models = {
        "sys": ModelConfig(name="sys", endpoint="e1", model="sys-id"),
        "abliterated": ModelConfig(name="abliterated", endpoint="e1", model="ablit-id"),
    }
    server.system_model = "sys"
    reg = EndpointRegistry(server)
    # unset uncensored role → None (NO system_model fallback: referral off)
    assert reg.for_uncensored({}, {}) is None
    assert reg.for_uncensored({"main": "sys"}, {}) is None
    # explicitly named → resolves the endpoint + ref
    _, ref = reg.for_uncensored({"uncensored": "abliterated"}, {"uncensored": "high"})
    assert ref.model == "ablit-id" and ref.endpoint == "e1"


def test_api_key_source_ladder(tmp_path, monkeypatch):
    """The Settings credential-source labels mirror resolve_api_key's precedence exactly —
    inline wins (flagged when it shadows a set secret) → secret → env file → none."""
    monkeypatch.setattr("rsched.secrets.store.load_secrets", lambda: {"K": "sk-stored"})
    assert api_key_source(api_key="sk-inline", key_var="K", key_env_file="") == {
        "source": "inline", "var": "K", "shadowed_secret": True}
    assert api_key_source(api_key="", key_var="K", key_env_file="") == {
        "source": "secret", "var": "K"}
    monkeypatch.setattr("rsched.secrets.store.load_secrets", dict)
    envf = tmp_path / "creds.env"
    envf.write_text("K=sk-file\n", encoding="utf-8")
    assert api_key_source(api_key="", key_var="K", key_env_file=str(envf)) == {
        "source": "env_file", "var": "K", "env_file": str(envf)}
    # env file CONFIGURED but the key is not in it: the resolver RAISES here, so the
    # label must flag the miss instead of reporting a benign keyless "none"
    assert api_key_source(api_key="", key_var="K",
                          key_env_file=str(tmp_path / "missing.env")) == {
        "source": "none", "var": "K", "env_file": str(tmp_path / "missing.env"),
        "env_file_miss": True}
    assert api_key_source(api_key="sk-i", key_var="", key_env_file="") == {
        "source": "inline", "var": None, "shadowed_secret": False}


def test_resolve_max_tokens_inheritance(tmp_path):
    reg = EndpointRegistry(catalog_server(tmp_path / "routines"))
    assert reg.resolve("prime")[1].max_tokens == 9000        # the model's own value wins
    assert reg.resolve("plain")[1].max_tokens == 7000        # inherits the endpoint default
    assert reg.resolve("backup")[1].max_tokens == DEFAULT_MODEL_MAX_TOKENS


def test_resolve_chain_skips_bad_entries(tmp_path):
    reg = EndpointRegistry(catalog_server(tmp_path / "routines"))
    # self-reference, duplicate, and unknown fallback names are all skipped
    assert [ref.name for _, ref in reg.resolve_chain("plain")] == ["plain", "backup"]
    assert [ref.name for _, ref in reg.resolve_chain("prime")] == ["prime", "backup"]
    assert [ref.name for _, ref in reg.resolve_chain("backup")] == ["backup"]


def _nested_server(routines_home) -> ServerConfig:
    """A tier whose only fallback is a sibling on the SAME endpoint, which itself declares the
    models that reach a different provider."""
    s = ServerConfig(
        endpoints={"proxy": EndpointConfig(kind="openai", base_url="http://127.0.0.1:1/v1"),
                   "other": EndpointConfig(kind="openai", base_url="http://127.0.0.1:2/v1")},
        models={"astra": ModelConfig(endpoint="proxy", model="m-astra", fallbacks=["opus"]),
                "opus": ModelConfig(endpoint="proxy", model="m-opus",
                                    fallbacks=["glm-a", "glm-b"]),
                "glm-a": ModelConfig(endpoint="other", model="m-glm-a"),
                "glm-b": ModelConfig(endpoint="other", model="m-glm-b", fallbacks=["astra"]),
                # a rung that cannot resolve: its endpoint does not exist
                "broken": ModelConfig(endpoint="nope", model="m-x", fallbacks=["glm-a"]),
                "head": ModelConfig(endpoint="proxy", model="m-h",
                                    fallbacks=["broken", "opus"])},
        system_model="astra")
    for name, ep in s.endpoints.items():
        ep.name = name
    for name, mc in s.models.items():
        mc.name = name
    s.routines_home = routines_home
    s.libraries_home = routines_home.parent / "test-library"
    return s


def test_resolve_chain_follows_fallbacks_transitively(tmp_path):
    """A FLAT chain contradicts the config that declares it: a tier whose one fallback sits on its
    own endpoint is one failure domain, though that fallback names models on another. The walk
    follows every member's own list and stops at a cycle (R1504)."""
    reg = EndpointRegistry(_nested_server(tmp_path / "routines"))
    names = [ref.name for _, ref in reg.resolve_chain("astra")]
    assert names == ["astra", "opus", "glm-a", "glm-b"]
    # every member resolves, and the chain escapes the primary's endpoint — the point of it
    assert {ep.name for ep, _ in reg.resolve_chain("astra")} == {"proxy", "other"}
    # a cycle back to the primary terminates instead of looping
    assert [ref.name for _, ref in reg.resolve_chain("glm-b")] == ["glm-b", "astra", "opus",
                                                                   "glm-a"]


def test_resolve_chain_breadth_first_keeps_the_authors_order(tmp_path):
    """Breadth-first, so order still expresses intent: everything the primary itself named is
    tried before anything only a fallback named."""
    reg = EndpointRegistry(_nested_server(tmp_path / "routines"))
    # head declares [broken, opus]; broken declares [glm-a]. glm-a must come AFTER opus,
    # because head chose opus itself and only `broken` chose glm-a. The tail (glm-b, then
    # astra through glm-b) is what transitivity adds.
    assert [ref.name for _, ref in reg.resolve_chain("head")] == ["head", "opus", "glm-a",
                                                                  "glm-b", "astra"]


def test_resolve_chain_unresolvable_rung_does_not_truncate_the_ladder(tmp_path):
    """`broken` names a missing endpoint, so as a FALLBACK it is skipped — but what it
    declared is still followed. A bad rung costs one model, not every model below it.
    """
    reg = EndpointRegistry(_nested_server(tmp_path / "routines"))
    names = [ref.name for _, ref in reg.resolve_chain("head")]
    assert "broken" not in names and "glm-a" in names   # skipped, but its declaration survived
    with pytest.raises(EndpointError):
        reg.resolve_chain("broken")


def test_for_model_avoids_cooling_provider(tmp_path):
    reg = EndpointRegistry(catalog_server(tmp_path / "routines"))
    assert reg.for_model("main", {}, {})[1].name == "prime"      # system_model fallback
    failover.mark_failed("epA", "m-a")
    assert reg.for_model("main", {}, {})[1].name == "backup"     # resolve-time avoidance
    failover.mark_failed("epB", "m-b")
    assert reg.for_model("main", {}, {})[1].name == "prime"      # all cooling → primary
