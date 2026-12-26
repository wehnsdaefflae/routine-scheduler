"""Which model a child run may name: a ROLE of the routine or a CATALOG name, the routine's main
model by default. An unusable name is refused before anything is built, with a sentence that names
the real catalog, and `list_models` is where a run reads that catalog."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from rsched.config import ModelRef
from rsched.endpoints.base import Completion, EndpointError
from rsched.engine.actions.validate import KIND_FIELDS, validate_action
from rsched.engine.children.manager import ChildRuns
from rsched.engine.models.listmodels import do_list_models


class _Ep:
    def __init__(self, text="reply"):
        self.calls = []
        self._text = text

    def complete(self, messages, **kw):
        self.calls.append(kw)
        return Completion(text=self._text, parsed=None, usage={"in": 1, "out": 1})


class _Registry:
    def __init__(self, unc=False):
        self.eps: dict[str, _Ep] = {}
        self.roles: list[str] = []
        self.names: list[str] = []
        self._unc = unc

    def for_model(self, kind, models, efforts):
        self.roles.append(kind)
        ep = self.eps.setdefault(kind, _Ep())
        return ep, ModelRef(f"{kind}-ep", f"{kind}-model")

    def for_name(self, name):
        self.names.append(name)
        ep = self.eps.setdefault(name, _Ep())
        return ep, ModelRef("cat-ep", f"{name}-model", name=name)

    def for_uncensored(self, models, efforts):
        if not self._unc:
            return None
        self.roles.append("uncensored")
        ep = self.eps.setdefault("uncensored", _Ep())
        return ep, ModelRef("unc-ep", "unc-model")

    def resolve(self, name):
        return _Ep(), ModelRef("cat-ep", f"{name}-model", name=name)


def _server(catalog=("glm-5", "opus-4")):
    """The server fields the refusal and `list_models` read: each model's `note`, and the
    configured endpoints the refusal names."""
    return SimpleNamespace(models={n: SimpleNamespace(fallbacks=[], note="") for n in catalog},
                           decision_models={}, endpoints={})


def _ctx(registry):
    return SimpleNamespace(registry=registry, routine=SimpleNamespace(models={}, efforts={}),
                           server=_server(), add_usage=lambda u: None)


def _child_ctx(registry):
    return SimpleNamespace(sub_counter=[0], depth=0,
                           budgets=SimpleNamespace(max_child_runs=5, max_child_depth=2),
                           registry=registry, routine=SimpleNamespace(models={}, efforts={}),
                           server=_server())


#: The manager's entry for each in-engine mode a run can ask for.
STARTERS = ("start_parallel", "start_sequential")


def test_schema_accepts_roles_and_catalog_names():
    """Neither a role nor a catalog name is an enum of the schema: membership is judged
    where the child is admitted, and that refusal can name the live catalog."""
    for action in (
        {"say": "s", "kind": "child", "mode": "sequential", "prompt": "p", "model": "uncensored"},
        {"say": "s", "kind": "child", "prompt": "p", "model": "main"},
        {"say": "s", "kind": "child", "prompt": "p", "model": "glm-5"},
    ):
        assert validate_action(action) == []


def test_only_a_child_run_takes_a_model_field():
    """A child run is the one action with a model of its own; a util call names its model
    among the util's arguments, so the field is refused on every other kind."""
    takers = {k for k, (req, opt) in KIND_FIELDS.items() if "model" in (*req, *opt)}
    assert takers == {"child"}
    assert validate_action({"say": "s", "kind": "util", "name": "x", "model": "main"}) != []


@pytest.mark.parametrize("start", STARTERS)
def test_an_unconfigured_uncensored_role_is_refused_before_a_child_is_built(start):
    mgr = ChildRuns(SimpleNamespace(ctx=_child_ctx(_Registry(unc=False))))
    obs = getattr(mgr, start)({"kind": "child", "prompt": "p", "model": "uncensored"})
    assert obs["rejected"] and "uncensored" in obs["reason"]


@pytest.mark.parametrize("start", STARTERS)
def test_an_unknown_model_is_refused_before_a_child_is_built_naming_the_catalog(start):
    """The refusal costs the tree nothing: no child is claimed for a call that named a model
    nobody has."""
    ctx = _child_ctx(_Registry())
    obs = getattr(ChildRuns(SimpleNamespace(ctx=ctx)), start)(
        {"kind": "child", "prompt": "p", "model": "nope-9"})
    assert obs["rejected"] and "nope-9" in obs["reason"] and "glm-5" in obs["reason"]
    assert ctx.sub_counter == [0]


def test_child_catalog_name_passes_prevalidation():
    mgr = ChildRuns(SimpleNamespace(ctx=_child_ctx(_Registry())))
    assert mgr._model_reason({"model": "glm-5"}) is None
    assert mgr._model_reason({"model": "main"}) is None
    assert mgr._model_reason({}) is None


def test_list_models_reports_roles_and_catalog():
    """The resolved role bindings and every catalog name a `model` field may carry; an unset
    uncensored role reads as None, never as an invented binding."""
    obs = do_list_models(_ctx(_Registry(unc=False)))
    assert obs["kind"] == "list_models"
    assert obs["roles"]["main"]["model"] == "main-model"
    assert obs["roles"]["tool_call"]["model"] == "tool_call-model"
    assert obs["roles"]["uncensored"] is None
    assert [m["name"] for m in obs["models"]] == ["glm-5", "opus-4"]
    assert obs["models"][0]["model"] == "glm-5-model"
    assert obs["models"][0]["fallbacks"] == []


def test_list_models_reports_an_unresolvable_uncensored_role_instead_of_raising():
    """A role naming a model the catalog no longer carries is that role's own error row, as
    it is for the other roles: an exception out of this always-available action would end
    the run."""
    class _GoneUncensored(_Registry):
        def for_uncensored(self, models, efforts):
            raise EndpointError("model 'retired' is not in the catalog")

    obs = do_list_models(_ctx(_GoneUncensored()))
    assert obs["roles"]["uncensored"] == {"error": "model 'retired' is not in the catalog"}
    assert obs["roles"]["main"]["model"] == "main-model"
