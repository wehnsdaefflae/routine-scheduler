"""A failover rig: a server whose catalog holds the routes a chain fails over between, and the
wiring that puts scripted endpoints behind them."""

from __future__ import annotations

from rsched.config import (
    EndpointConfig,
    ModelConfig,
    ServerConfig,
)
from rsched.endpoints import EndpointRegistry, InstrumentedEndpoint
from scripted_endpoint import ScriptedEndpoint

TS = "20260717-080000"


def catalog_server(routines_home) -> ServerConfig:
    """Two endpoints and three models: `prime` falls back to `backup`, `plain` to a chain with a
    repeat and an unknown name in it, `backup` to nothing."""
    s = ServerConfig(
        endpoints={"epA": EndpointConfig(kind="openai", base_url="http://127.0.0.1:1/v1",
                                         max_tokens=7000),
                   "epB": EndpointConfig(kind="openai", base_url="http://127.0.0.1:2/v1")},
        models={"prime": ModelConfig(endpoint="epA", model="m-a", max_tokens=9000,
                                     fallbacks=["backup"]),
                "plain": ModelConfig(endpoint="epA", model="m-p",
                                     fallbacks=["plain", "backup", "backup", "ghost"]),
                "backup": ModelConfig(endpoint="epB", model="m-b")},
        system_model="prime")
    for name, ep in s.endpoints.items():
        ep.name = name
    for name, mc in s.models.items():
        mc.name = name
    s.routines_home = routines_home
    s.libraries_home = routines_home.parent / "test-library"
    return s


def wire_endpoints(monkeypatch, server, replies_by_endpoint) -> dict[str, ScriptedEndpoint]:
    """run_routine over the REAL EndpointRegistry chain/pick logic, with each configured
    endpoint served by its own ScriptedEndpoint (the transport is the only fake)."""
    import rsched.engine.loop.loop as loop_mod
    import rsched.engine.loop.runtime as runtime_mod

    monkeypatch.setattr(loop_mod, "POLL_S", 0.02)
    eps = {}
    for name, replies in replies_by_endpoint.items():
        eps[name] = ScriptedEndpoint(replies)
        eps[name].name = name   # cooldown marks key on the CONFIG endpoint name

    class ChainRegistry(EndpointRegistry):
        def get(self, name):
            return InstrumentedEndpoint(eps[name])

    monkeypatch.setattr(runtime_mod, "EndpointRegistry", lambda s: ChainRegistry(server))
    return eps


# The names these builders had; an importer still using one moves to the name on the right.
_catalog_server = catalog_server
_wire = wire_endpoints
