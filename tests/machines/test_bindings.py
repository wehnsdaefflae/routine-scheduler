"""A routine's `machines:` names, the server's catalog and the secrets store become the two variables a
util reads, and those reach a util ONLY when its header declares them."""

from __future__ import annotations

import json
from pathlib import Path

from ctx_builders import make_ctx
from helpers import server_config, util_library
from rsched.config import MachineConfig, RoutineConfig, load_server_config
from rsched.engine.actions.exec_env import _machine_env, extra_secrets
from rsched.execution import childenv
from rsched.machines import bindings
from rsched.secrets import store as secrets

DECLARING = '''"""remoteish — declares the machine vars.

usage: gu remoteish
tags: test
secrets: RSCHED_MACHINES, RSCHED_MACHINE_KEYS
net: outbound
fs: roots
"""
print("hi")
'''

PLAIN = '''"""plainish — declares no secrets.

usage: gu plainish
tags: test
"""
print("hi")
'''


def _mac(name, **kw):
    m = MachineConfig(host=kw.pop("host", "10.0.0.9"), user=kw.pop("user", "rs"), **kw)
    m.name = name
    return m


# ---- resolution --------------------------------------------------------------------------


def test_resolve_builds_metadata_and_keys():
    cat = {"gpu": _mac("gpu", key_var="GPU_KEY", host_key="ssh-ed25519 AAor", tags=["gpu"],
                       description="RTX 4090")}
    meta, keys, warnings = bindings.resolve_machines(["gpu"], cat, {"GPU_KEY": "PEM"})
    assert warnings == []
    assert keys == {"gpu": "PEM"}
    assert meta[0]["name"] == "gpu" and meta[0]["has_key"] is True
    assert meta[0]["has_host_key"] is True and meta[0]["tags"] == ["gpu"]


def test_resolve_warns_on_missing_catalog_and_unset_key():
    cat = {"gpu": _mac("gpu", key_var="GPU_KEY")}          # key_var set but secret absent
    meta, keys, warnings = bindings.resolve_machines(["gpu", "ghost"], cat, {})
    assert keys == {}                                      # no PEM available
    assert any("ghost" in w and "not in the catalog" in w for w in warnings)
    assert any("GPU_KEY" in w and "not set" in w for w in warnings)
    # metadata is still returned for the catalogued-but-keyless machine (so `remote list` shows it)
    assert [m["name"] for m in meta] == ["gpu"] and meta[0]["has_key"] is False


def test_resolve_warns_when_no_key_var():
    _meta, keys, warnings = bindings.resolve_machines(["gpu"], {"gpu": _mac("gpu")}, {})
    assert keys == {} and any("no key_var" in w for w in warnings)


def test_machines_for_routine_env_shape():
    cat = {"gpu": _mac("gpu", key_var="GPU_KEY")}
    env, warnings = bindings.machines_for_routine(["gpu"], cat, secrets={"GPU_KEY": "PEM"})
    assert set(env) == {bindings.MACHINES_VAR, bindings.MACHINE_KEYS_VAR}
    assert json.loads(env[bindings.MACHINE_KEYS_VAR]) == {"gpu": "PEM"}
    assert json.loads(env[bindings.MACHINES_VAR])[0]["host"] == "10.0.0.9"
    assert warnings == []


def test_machines_for_routine_no_bindings():
    assert bindings.machines_for_routine([], {}) == ({}, [])


def test_machine_env_vars():
    assert bindings.machine_env_vars() == {"RSCHED_MACHINES", "RSCHED_MACHINE_KEYS"}


def test_dedupes_bindings():
    cat = {"gpu": _mac("gpu", key_var="K")}
    _meta, keys, warnings = bindings.resolve_machines(["gpu", "gpu"], cat, {"K": "P"})
    assert keys == {"gpu": "P"} and warnings == []


# ---- the declared-variable gate --------------------------------------------------------------


def test_declared_machine_vars_injected(tmp_path):
    home = util_library(tmp_path, "remoteish", DECLARING)
    env = childenv.util_env(home, "remoteish",
                               {"RSCHED_MACHINES": "[]", "RSCHED_MACHINE_KEYS": '{"g":"PEM"}'})
    assert env["RSCHED_MACHINE_KEYS"] == '{"g":"PEM"}'
    assert env["RSCHED_MACHINES"] == "[]"


def test_undeclared_machine_vars_absent(tmp_path):
    home = util_library(tmp_path, "plainish", PLAIN)
    env = childenv.util_env(home, "plainish", {"RSCHED_MACHINE_KEYS": '{"g":"PEM"}'})
    assert "RSCHED_MACHINE_KEYS" not in env


def test_machine_keys_scrubbed_even_if_inherited(tmp_path, monkeypatch):
    # the engine injects the key via extra_secrets; an undeclaring util gets NEITHER the injected
    # value NOR any inherited one (the scrub pops it), so the key never leaks to the wrong util
    monkeypatch.setenv("RSCHED_MACHINE_KEYS", "leaked")
    home = util_library(tmp_path, "plainish", PLAIN)
    env = childenv.util_env(home, "plainish", {"RSCHED_MACHINE_KEYS": '{"g":"PEM"}'})
    assert "RSCHED_MACHINE_KEYS" not in env


def test_ssh_agent_vars_always_stripped(tmp_path, monkeypatch):
    # SSH_AUTH_SOCK / SSH_AGENT_PID never reach a util (they'd bypass the machine binding)
    monkeypatch.setenv("SSH_AUTH_SOCK", "agent.sock")
    monkeypatch.setenv("SSH_AGENT_PID", "1234")
    home = util_library(tmp_path, "plainish", PLAIN)
    env = childenv.util_env(home, "plainish", {})
    assert "SSH_AUTH_SOCK" not in env and "SSH_AGENT_PID" not in env


# ---- what a call is handed ------------------------------------------------------------------


def _ctx(home: Path, bound: list[str], catalog: dict):
    """One real run context for all three injection reads."""
    return make_ctx(home, slug="mach",
                    server=server_config(machines=catalog, routines_home=home),
                    routine_overrides={"machines": bound})


def test_machine_env_resolves_bindings(monkeypatch, tmp_path):
    monkeypatch.setattr(secrets, "load_secrets", lambda: {"GPU_KEY": "PEM"})
    env = _machine_env(_ctx(tmp_path, ["gpu"], {"gpu": _mac("gpu", key_var="GPU_KEY")}), "remote")
    assert json.loads(env[bindings.MACHINE_KEYS_VAR]) == {"gpu": "PEM"}


def test_machine_env_no_bindings(tmp_path):
    assert _machine_env(_ctx(tmp_path, [], {}), "remote") == {}


def test_extra_secrets_merges_connections_and_machines(monkeypatch, tmp_path):
    monkeypatch.setattr(secrets, "load_secrets", lambda: {"GPU_KEY": "PEM"})
    env = extra_secrets(_ctx(tmp_path, ["gpu"], {"gpu": _mac("gpu", key_var="GPU_KEY")}))
    assert bindings.MACHINE_KEYS_VAR in env


# ---- the config -------------------------------------------------------------------------


def test_catalog_parses_and_names_fill(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(
        "machines:\n"
        "  gpu-box:\n    host: 10.0.0.9\n    user: rs\n    key_var: GPU_KEY\n    tags: [gpu]\n"
        "  bad:\n    user: rs\n",   # missing host → dropped with a problem
        encoding="utf-8")
    cfg, problems = load_server_config(path)
    assert list(cfg.machines) == ["gpu-box"] and cfg.machines["gpu-box"].name == "gpu-box"
    assert cfg.machines["gpu-box"].port == 22
    assert any("bad" in p for p in problems)


def test_routine_binding_none_as_absent(tmp_path):
    d = str(tmp_path / "r")
    rc = RoutineConfig.model_validate({"slug": "r", "dir": d, "machines": None})
    assert rc.machines == []
    rc2 = RoutineConfig.model_validate({"slug": "r", "dir": d, "machines": ["a", "b"]})
    assert rc2.machines == ["a", "b"]


def test_unknown_machine_key_surfaced(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("machines:\n  g:\n    host: h\n    user: u\n    bogus: 1\n", encoding="utf-8")
    _cfg, problems = load_server_config(path)
    assert any("machines.g.bogus" in p for p in problems)
