"""`rsched.api` as a promise: what it offers is recorded, documented and complete, and nothing in it
goes away without a new major version."""

from __future__ import annotations

import copy
import inspect
import json
import subprocess
import sys
from pathlib import Path

import pytest

import api_surface
from rsched import api
from rsched.config import base, models
from rsched.execution import scriptapi

DOC = Path(__file__).resolve().parents[2] / "docs" / "authoring.md"

#: The uppercase names of the surface that are no config constant, and what each is.
NOT_CONFIG = {
    "ACTION_KINDS": "the engine's action vocabulary",
    "API_VERSION": "the version of this surface",
    "BY_RULE": "an overhead bucket",
    "CONFIG_CONSTANTS": "the mapping itself",
    "FRICTION": "an overhead bucket",
    "HEALTH_EVENTS": "the health stream's vocabulary",
    "OVERHEAD_THRESHOLD": "a measure's limit",
    "PROCESS": "an overhead bucket",
    "SIGNALS": "what a change is judged by",
    "TASK": "an overhead bucket",
}


def test_the_surface_is_the_recorded_one():
    assert api_surface.surface(api) == api_surface.recorded(), (
        "rsched.api changed. Set API_VERSION (a removal or a changed meaning is a new major and "
        "a CHANGELOG line, a new name a new minor), then: "
        "python tests/support/api_surface.py --update")


@pytest.mark.parametrize(("change", "why"), [
    (lambda s: s["names"].pop("write_contract"), "write_contract is gone"),
    (lambda s: s["names"].update(fold_legs="()"), "fold_legs was"),
    (lambda s: s["names"]["RoutineConfig"].remove("rules"), "RoutineConfig.rules is gone"),
    (lambda s: s["names"].update(added="str"), "new minor"),
])
def test_a_change_is_recorded_only_under_the_version_it_needs(change, why):
    old = api_surface.recorded()
    new = copy.deepcopy(old)
    change(new)
    assert why in api_surface.refusal(old, new)
    assert not api_surface.refusal(old, {**new, "version": "99.0"})


def test_every_name_is_explained_to_a_script_author():
    text = DOC.read_text(encoding="utf-8")
    assert [n for n in api.__all__ if f"`{n}`" not in text] == []
    assert [n for n in api.__all__ if inspect.isfunction(getattr(api, n))
            and not inspect.getdoc(getattr(api, n))] == []


def test_every_default_and_role_word_of_the_config_is_offered():
    """A default added to the config vocabulary is one an auditing script would miss."""
    constants = {name for module in (base, models) for name in vars(module) if name.isupper()}
    assert constants - set(api.__all__) == set()
    assert constants == set(api.CONFIG_CONSTANTS)
    assert {n for n in constants if scriptapi._replacement(f"rsched.x.{n}") != n} == set()


def test_every_uppercase_name_is_a_config_constant_or_said_not_to_be():
    """A new constant belongs in `CONFIG_CONSTANTS` or in `NOT_CONFIG` above; an auditing script
    takes the first as the whole config vocabulary."""
    uppercase = {name for name in api.__all__ if name.isupper()}
    assert set(api.CONFIG_CONSTANTS) == uppercase - set(NOT_CONFIG)
    assert set(NOT_CONFIG) <= uppercase


def test_the_config_constants_are_the_exported_objects_and_cannot_be_reassigned():
    assert [n for n, value in api.CONFIG_CONSTANTS.items() if value is not getattr(api, n)] == []
    with pytest.raises(TypeError):
        api.CONFIG_CONSTANTS["TASK"] = "x"  # type: ignore[index]


def test_the_config_constants_render_as_json_the_way_the_doc_says():
    rendered = json.loads(json.dumps(dict(api.CONFIG_CONSTANTS), default=sorted))
    assert set(rendered) == set(api.CONFIG_CONSTANTS)
    for name, value in api.CONFIG_CONSTANTS.items():
        if isinstance(value, set | frozenset):
            assert rendered[name] == sorted(value), name
        else:
            assert rendered[name] == (list(value) if isinstance(value, tuple) else value), name


def test_every_replacement_the_finding_names_exists():
    assert set(scriptapi.REPLACEMENTS.values()) - set(api.__all__) == set()


def test_importing_it_brings_in_neither_the_daemon_nor_the_web_app():
    code = ("import sys, rsched.api\n"
            "print([m for m in sys.modules if m.split('.')[:2] in "
            "(['rsched', 'daemon'], ['rsched', 'web'], ['rsched', 'cli'])])")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


@pytest.mark.parametrize(("engine", "warned"), [("0.0.1", True), ("", False)])
def test_a_scheduler_replaced_under_a_live_run_is_said(monkeypatch, engine, warned):
    monkeypatch.setenv(scriptapi.ENGINE_VERSION_VAR, engine)
    out = subprocess.run([sys.executable, "-c", "import rsched.api"], capture_output=True,
                         text=True, check=True)
    assert ("this run's engine is rsched 0.0.1" in out.stderr) is warned
