"""The instance-wide default for the `uncensored` role: an unset role takes it, `off` refers nothing."""

from __future__ import annotations

import pytest
import yaml
from fastapi import HTTPException

from helpers import server_config
from rsched.config import (
    EndpointConfig,
    ModelConfig,
    RoutineConfig,
    load_server_config,
    uncensored_model,
)
from rsched.endpoints import EndpointRegistry

_MODELS = {"Big": "vendor/big", "Free": "vendor/free-uncensored", "Wild": "vendor/wild"}


def _server(**attrs):
    eps = {"ep": EndpointConfig(name="ep", kind="openai", base_url="http://x/v1", key_var="K")}
    models = {name: ModelConfig(name=name, endpoint="ep", model=mid)
              for name, mid in _MODELS.items()}
    return server_config(endpoints=eps, models=models, system_model="Big", **attrs)


def _target(server, models, efforts=None):
    picked = EndpointRegistry(server).for_uncensored(models, efforts or {})
    return picked[1] if picked else None


def test_an_unset_role_takes_the_fleet_default_at_its_effort():
    server = _server(system_uncensored_model="Free", system_uncensored_effort="max")

    ref = _target(server, {})

    assert ref.model == "vendor/free-uncensored"
    assert ref.effort == "max"
    # the routine's own effort outranks the default's
    assert _target(server, {}, {"uncensored": "low"}).effort == "low"


def test_a_routine_that_names_its_own_model_keeps_it_at_its_own_effort():
    server = _server(system_uncensored_model="Free", system_uncensored_effort="max")

    ref = _target(server, {"uncensored": "Wild"})

    assert ref.model == "vendor/wild"
    assert ref.effort is None                # never the default's effort on another model


def test_off_refers_nothing_even_with_a_fleet_default():
    server = _server(system_uncensored_model="Free")

    assert _target(server, {"uncensored": "off"}) is None
    assert uncensored_model(server, {"uncensored": "off"}) == ""


def test_with_no_default_an_unset_role_is_referral_off_never_the_system_model():
    server = _server()

    assert _target(server, {}) is None
    assert uncensored_model(server, {}) == ""


def test_the_default_is_validated_like_the_other_pointers(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump({"system_uncensored_model": "Ghost",
                                    "system_uncensored_effort": "screaming"}), encoding="utf-8")

    cfg, problems = load_server_config(path)

    assert [p for p in problems if p.startswith("system_uncensored_model:")]
    assert cfg.system_uncensored_effort == ""
    assert [p for p in problems if p.startswith("system_uncensored_effort:")]


def test_the_patch_surface_and_the_settings_route_carry_the_pointer():
    from rsched.settings import configflow
    from rsched.web.settings import router as settings_router
    from rsched.web.settings.serverpatch import ServerPatch, _catalog_problem

    assert {"system_uncensored_model", "system_uncensored_effort"} <= configflow.SERVER_PATCH_FIELDS
    assert set(ServerPatch.model_fields) == configflow.SERVER_PATCH_FIELDS
    assert "not a catalog model" in _catalog_problem(_server(), {"system_uncensored_model": "X"})
    mounted: set[str] = set()
    for inc in settings_router.routes:
        sub = getattr(inc, "original_router", None)
        mounted |= {rt.path for rt in (sub.routes if sub else [inc]) if hasattr(rt, "path")}
    assert "/settings/uncensored-model" in mounted


def test_off_is_a_valid_value_for_the_uncensored_role_only():
    from rsched.config.rolecatalog import roles_problem
    from rsched.settings.config_fields import validate_models

    server = _server()

    assert validate_models(server, {"uncensored": "off"}) == {"uncensored": "off"}
    assert roles_problem(server, {"uncensored": "off"}) == ""
    with pytest.raises(HTTPException):
        validate_models(server, {"main": "off"})


def test_an_orphan_uncensored_effort_is_judged_against_the_instance(tmp_path):
    from rsched.config.rolecatalog import orphan_uncensored_effort

    cfg = RoutineConfig(name="r", slug="r", dir=tmp_path, efforts={"uncensored": "max"})

    assert orphan_uncensored_effort(_server(), cfg)                       # resolves to nothing
    assert not orphan_uncensored_effort(_server(system_uncensored_model="Free"), cfg)
    cfg.models = {"uncensored": "off"}
    assert not orphan_uncensored_effort(_server(), cfg)                   # deliberately off


def test_the_instance_check_names_an_unresolvable_uncensored_default():
    from rsched.config.conformance import system_model_problems

    mine = [p for p in system_model_problems(_server(system_uncensored_model="Ghost"))
            if p.startswith("system_uncensored_model ")]

    assert len(mine) == 1
    assert "not in the model catalog" in mine[0]
