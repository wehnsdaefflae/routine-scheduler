"""The SUPERVISOR role is a chat role beside main, tool_call and uncensored. Unset, it resolves to
the routine's own main model, so a dispatch may name it unconditionally; set, the overseer may
differ from the worker it judges (D164)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from rsched.config import (
    MODEL_KINDS,
    ROUTINE_MODEL_ROLES,
    EndpointConfig,
    ModelConfig,
    ServerConfig,
)
from rsched.config.base import supervisor_role
from rsched.endpoints import EndpointRegistry
from rsched.engine.children.manager import ChildRuns
from rsched.engine.models.listmodels import do_list_models


@pytest.fixture
def registry():
    """A registry over a three-model catalog, resolving through the real for_* methods. The
    system model is a THIRD model, so "falls back to main" and "falls back to the system
    model" cannot be confused for one another.
    """
    server = ServerConfig()
    server.endpoints = {"e1": EndpointConfig(name="e1", kind="openai", base_url="http://x")}
    server.models = {
        "sys": ModelConfig(name="sys", endpoint="e1", model="sys-id"),
        "worker": ModelConfig(name="worker", endpoint="e1", model="m-worker"),
        "overseer": ModelConfig(name="overseer", endpoint="e1", model="m-overseer"),
    }
    server.system_model = "sys"
    return EndpointRegistry(server)


def test_the_role_is_one_of_the_chat_roles():
    """Every reader of a chat role — efforts, the mid-run switch, the patch validator — resolves it
    through the chat catalog."""
    assert "supervisor" in MODEL_KINDS
    assert "supervisor" in ROUTINE_MODEL_ROLES


def _resolved(registry, models):
    """What a supervisory child actually runs on: the rule, then the ordinary role resolve —
    the same two steps a child build and list_models take."""
    return registry.for_model(supervisor_role(models), models, {})[1].name


def test_an_unset_supervisor_resolves_to_the_routines_own_main(registry):
    """The routine's MAIN and not the server's system model, wherever main points; with nothing set
    at all it lands where main lands."""
    assert supervisor_role({}) == "main"
    assert supervisor_role({"main": "worker"}) == "main"
    assert _resolved(registry, {"main": "worker"}) == "worker"
    assert _resolved(registry, {"main": "overseer"}) == "overseer"
    assert _resolved(registry, {}) == registry.for_model("main", {}, {})[1].name


def test_a_configured_supervisor_is_used_and_may_differ_from_the_worker(registry):
    """The overseer is configurable, including weaker than the worker it judges."""
    models = {"main": "worker", "supervisor": "overseer"}
    assert supervisor_role(models) == "supervisor"
    assert _resolved(registry, models) == "overseer"


def test_the_role_needs_no_configuration_to_be_used_as_an_override():
    """Unlike `uncensored`, which refuses when unset, a `model: supervisor` override always
    resolves; a name that is neither a role nor a catalog model is taught the alternatives."""
    ctx = SimpleNamespace(routine=SimpleNamespace(models={}, efforts={}),
                          server=SimpleNamespace(models={"worker": object()}),
                          registry=SimpleNamespace(for_uncensored=lambda *_a: None))
    mgr = ChildRuns.__new__(ChildRuns)
    mgr.parent = SimpleNamespace(ctx=ctx)
    assert mgr._model_reason({"model": "supervisor"}) is None
    assert mgr._model_reason({"model": "main"}) is None
    assert "not configured" in (mgr._model_reason({"model": "uncensored"}) or "")
    assert "neither a role" in (mgr._model_reason({"model": "no-such-model"}) or "")


def test_list_models_reports_the_binding_and_whether_it_is_configured(registry):
    """So a run can tell an inherited main from a chosen overseer."""
    ctx = SimpleNamespace(registry=registry, server=registry.server,
                          routine=SimpleNamespace(models={"main": "worker"}, efforts={}))
    inherited = do_list_models(ctx)["roles"]["supervisor"]
    assert (inherited["catalog"], inherited["configured"]) == ("worker", False)
    ctx.routine.models["supervisor"] = "overseer"
    chosen = do_list_models(ctx)["roles"]["supervisor"]
    assert (chosen["catalog"], chosen["configured"]) == ("overseer", True)
