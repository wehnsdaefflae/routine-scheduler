"""config.yaml as the loader reads it: every key a deployed file carries loads, and one bad key or
entry becomes a problem line plus its default, never a crash or a discarded config.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from rsched.config import (
    DEFAULT_CONTEXT_TOKENS,
    DEFAULT_MODEL_MAX_TOKENS,
    EndpointConfig,
    ServerConfig,
    load_server_config,
)
from rsched.config import server as server_mod
from rsched.endpoints import EndpointRegistry
from rsched.reminders.curated import reminders_home


def _load_server(tmp_path, data: dict) -> tuple[ServerConfig, list[str]]:
    p = tmp_path / "config.yaml"
    p.write_text(yaml.safe_dump(data), encoding="utf-8")
    return load_server_config(p)


def test_deployed_config_keys_load_exactly(tmp_path):
    """The keys a deployed config.yaml carries all load, with nothing reported: a key the loader
    stopped reading would silently take its default on the next start."""
    server, problems = _load_server(tmp_path, {
        "bind": "0.0.0.0",  # noqa: S104 — fixture value, nothing binds in tests
        "port": 9000,
        "token": "s3cret",
        "routines_home": str(tmp_path / "routines"),
        "libraries_home": str(tmp_path / "libs"),
        "libraries_remote": "git@github.com:me/libs.git",
        "max_concurrent_runs": 3,
        "registry_rescan_s": 15,
        "endpoints": {
            "openrouter": {"kind": "openai", "base_url": "https://openrouter.ai/api/v1",
                           "api_key": "sk-or-xyz", "key_var": "OPENROUTER_KEY",
                           "schema_mode": "none", "context_tokens": 180_000},
            "cc": {"kind": "anthropic"},
        },
        "models": {"ds": {"endpoint": "openrouter", "model": "deepseek/deepseek-chat",
                          "multimodal": False, "context_tokens": 200_000}},
        "system_model": "ds", "system_effort": "high",
    })
    assert problems == []
    assert (server.bind, server.port, server.token) == ("0.0.0.0", 9000, "s3cret")  # noqa: S104
    assert server.routines_home == tmp_path / "routines"
    assert server.libraries_home == tmp_path / "libs"
    assert server.libraries_remote == "git@github.com:me/libs.git"
    assert (server.max_concurrent_runs, server.registry_rescan_s) == (3, 15)
    ep = server.endpoints["openrouter"]
    assert ep.name == "openrouter" and ep.kind == "openai"
    assert ep.base_url == "https://openrouter.ai/api/v1" and ep.api_key == "sk-or-xyz"
    assert ep.key_var == "OPENROUTER_KEY" and ep.schema_mode == "none"
    assert ep.context_tokens == 180_000
    assert server.endpoints["cc"].kind == "anthropic"
    mc = server.models["ds"]
    assert mc.name == "ds" and mc.endpoint == "openrouter" and mc.model == "deepseek/deepseek-chat"
    assert mc.multimodal is False and mc.context_tokens == 200_000
    assert server.system_model == "ds" and server.system_effort == "high"
    # derived properties hang off libraries_home
    assert server.rules_home == server.libraries_home / "rules"
    assert server.permissions_home == server.libraries_home / "permissions"


def test_the_reminders_home_is_the_reminder_stores_own(tmp_path):
    """`ServerConfig.reminders_home` and the reminder store name ONE directory. The config
    spells the library subdir itself, because it sits below the store, so this comparison is
    what keeps the two from drifting."""
    server = ServerConfig(libraries_home=tmp_path / "libs")
    assert server.reminders_home == reminders_home(server.libraries_home)


def test_server_defaults_and_missing_file(tmp_path):
    server, problems = load_server_config(tmp_path / "nope.yaml")
    assert len(problems) == 1 and "not found" in problems[0]
    assert server.port == 8321 and server.endpoints == {}
    assert server.models == {} and server.system_model == ""


def test_server_bad_keys_degrade_per_key(tmp_path):
    """One bad key never poisons the rest: it is reported and falls back to its default."""
    server, problems = _load_server(tmp_path, {
        "port": "not-a-port", "bind": "10.0.0.1",
        "endpoints": {"good": {"kind": "openai", "base_url": "http://x"},
                      "bad": {"kind": "smtp"}},
        "models": {"m": {"endpoint": "good", "model": "m"}},
        "system_model": "m",
    })
    text = " | ".join(problems)
    assert "port" in text and "endpoints.bad.kind" in text
    assert server.port == 8321                      # bad key → default
    assert server.bind == "10.0.0.1"                # good key survives
    assert set(server.endpoints) == {"good"}        # bad endpoint skipped, good one kept
    assert server.system_model == "m" and server.models["m"].endpoint == "good"


def test_server_bounds_hold_for_a_hand_edited_file(tmp_path):
    """The bounds the settings page enforces hold at load too: a run semaphore sized at zero
    starts no run and says nothing, a negative one raises out of the daemon's boot, and a port
    outside 1-65535 cannot be bound."""
    server, problems = _load_server(tmp_path, {
        "max_concurrent_runs": 0, "registry_rescan_s": -5, "port": 70000,
        "machines": {"gpu": {"host": "h", "user": "u", "port": 0}}})
    text = " | ".join(problems)
    for key in ("max_concurrent_runs", "registry_rescan_s", "port", "machines.gpu.port"):
        assert key in text, key
    assert (server.max_concurrent_runs, server.registry_rescan_s, server.port) == (2, 30, 8321)
    assert server.machines["gpu"].port == 22


@pytest.mark.parametrize("key", ["sandbox", "vm_isolation"])
@pytest.mark.parametrize("written", ["off", '"off"', "false"])
def test_a_bare_off_switches_an_isolation_layer_off(tmp_path, key, written):
    """YAML reads a bare `off` as false. Refused, it would leave the layer on its default —
    for the jail the opposite of what the file says."""
    p = tmp_path / "config.yaml"
    p.write_text(f"{key}: {written}\n", encoding="utf-8")
    cfg, problems = load_server_config(p)
    assert (getattr(cfg, key), problems) == ("off", [])


def test_only_a_bare_off_is_taken_as_an_isolation_word(tmp_path):
    """A bare `on` names neither strict nor permissive, so it stays a reported problem."""
    p = tmp_path / "config.yaml"
    p.write_text("sandbox: on\nvm_isolation: on\n", encoding="utf-8")
    cfg, problems = load_server_config(p)
    assert (cfg.sandbox, cfg.vm_isolation) == ("permissive", "off")
    assert [line.split(":")[0] for line in problems] == ["sandbox", "vm_isolation"]


def test_server_unknown_system_model_and_model_endpoint_flagged(tmp_path):
    # system_model must name a catalog model; a catalog model's endpoint must be configured
    server, problems = _load_server(tmp_path, {
        "system_model": "ghost",
        "models": {"orphan": {"endpoint": "nope", "model": "m"}}})
    assert any("system_model" in p and "ghost" in p for p in problems)
    assert any("models.orphan" in p and "nope" in p for p in problems)
    assert server.system_model == "ghost"   # kept — the UI shows the problem


def test_server_unknown_endpoint_and_model_keys_flagged(tmp_path):
    """extra="ignore" drops unknown keys silently — the loader surfaces each mistyped
    endpoint/model key as a problem line (a warning; the entry still loads)."""
    server, problems = _load_server(tmp_path, {
        "endpoints": {"e": {"kind": "openai", "base_url": "http://x", "multimodal": True}},
        "models": {"m": {"endpoint": "e", "model": "id", "contxt_chars": 5}},
        "system_model": "m",
    })
    text = " | ".join(problems)
    assert "endpoints.e.multimodal: unknown key" in text
    assert "models.m.contxt_chars: unknown key" in text
    assert set(server.endpoints) == {"e"} and set(server.models) == {"m"}  # warn, never fail


def test_a_key_nothing_reads_is_reported_and_ignored(tmp_path):
    """There is no alias for a misspelled or retired key: it is named, and what it meant to set
    keeps its default, so the file never seems to say more than it does."""
    server, problems = _load_server(tmp_path, {"max_runs": 9, "port": 9000})
    assert problems == ["max_runs: unknown config.yaml key — check the spelling (ignored)"]
    assert (server.max_concurrent_runs, server.port) == (2, 9000)


def test_endpoint_key_var_defaults_per_kind():
    """key_var left unset falls to the KIND's own key variable — an openai endpoint must
    never default to the Anthropic key."""
    assert EndpointConfig(name="a", kind="anthropic").key_var == "ANTHROPIC_API_KEY"
    assert EndpointConfig(name="o", kind="openai", base_url="http://x").key_var == "OPENAI_API_KEY"
    # an explicit key_var always wins over the kind default
    ep = EndpointConfig(name="o2", kind="openai", base_url="http://x", key_var="OPENROUTER_KEY")
    assert ep.key_var == "OPENROUTER_KEY"


def test_a_catalog_entry_naming_no_limits_takes_the_declared_ones(tmp_path):
    """An endpoint that states no window has `DEFAULT_CONTEXT_TOKENS`, and a model whose route
    states no output cap resolves to `DEFAULT_MODEL_MAX_TOKENS`: the values
    `rsched.api.CONFIG_CONSTANTS` tells a script an omitted setting means."""
    server, problems = _load_server(tmp_path, {
        "endpoints": {"e": {"kind": "openai", "base_url": "http://x/v1"}},
        "models": {"m": {"endpoint": "e", "model": "m"}}, "system_model": "m"})
    assert problems == [] and server.endpoints["e"].context_tokens == DEFAULT_CONTEXT_TOKENS
    _, ref = EndpointRegistry(server).for_system()
    assert (ref.context_tokens, ref.max_tokens) == (DEFAULT_CONTEXT_TOKENS,
                                                    DEFAULT_MODEL_MAX_TOKENS)


def test_catalog_max_tokens_and_fallbacks(tmp_path):
    """The catalog carries per-model max_tokens (endpoint default inheritable) and the
    ordered `fallbacks:` chain; bad chain entries are reported, never silently applied."""
    cfg, problems = _load_server(tmp_path, {
        "endpoints": {"e": {"kind": "openai", "base_url": "http://x/v1", "max_tokens": 9000}},
        "models": {
            "a": {"endpoint": "e", "model": "a-id", "max_tokens": 5000,
                  "fallbacks": ["a", "ghost", "b"]},
            "b": {"endpoint": "e", "model": "b-id"},
        },
    })
    assert cfg.models["a"].max_tokens == 5000
    assert cfg.models["b"].max_tokens is None          # inherits at resolve time
    assert cfg.endpoints["e"].max_tokens == 9000
    assert cfg.models["a"].fallbacks == ["a", "ghost", "b"]   # kept verbatim; resolve skips
    assert any("fallbacks must not name the model itself" in x for x in problems)
    assert any("fallback 'ghost' is not a catalog model" in x for x in problems)
    assert not any("'b'" in x for x in problems)       # a valid fallback raises no problem


def test_a_home_naming_no_account_is_a_problem_line_not_a_crash(tmp_path):
    """`~bob/x` for an account that does not exist makes pathlib raise RuntimeError, which
    pydantic does not turn into a validation error, so the loader has to: it promises a problem
    line per bad key."""
    server, problems = _load_server(tmp_path, {"routines_home": "~nosuchuser-rsched/r",
                                               "port": 9000})
    assert any(p.startswith("routines_home:") for p in problems)
    assert server.port == 9000 and "nosuchuser" not in str(server.routines_home)


def test_the_public_url_is_blank_until_it_is_set(tmp_path):
    """Blank means the console has no address to give an OAuth provider or a push message, so
    the loader never guesses one."""
    assert _load_server(tmp_path, {})[0].public_url == ""
    server, problems = _load_server(tmp_path, {"public_url": "https://host.ts.net"})
    assert (server.public_url, problems) == ("https://host.ts.net", [])


def test_unreadable_server_config_is_a_problem_line_not_a_traceback(tmp_path, monkeypatch):
    """A config the process may not read loads as the defaults with the reason: a sandboxed util
    meets exactly that. The read is refused here, not the mode bits, which root ignores."""
    def refuse(path, default=None):
        raise PermissionError(13, "Permission denied", str(path))

    cfg = tmp_path / "config.yaml"
    cfg.write_text("token: x\n", encoding="utf-8")
    monkeypatch.setattr(server_mod, "read_yaml", refuse)
    server, problems = load_server_config(cfg)
    assert any("unreadable" in p for p in problems)
    assert server.source == cfg


def test_bare_serverconfig_is_hermetic_under_pytest(tmp_path):
    """A bare ServerConfig() built inside a test points at tmp, never at the real homes: a
    fixture run would otherwise append its failures to the live health stream."""
    s = ServerConfig()
    assert str(Path.home()) not in str(s.routines_home)
    assert str(Path.home()) not in str(s.libraries_home)
