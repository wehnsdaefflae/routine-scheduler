"""How the browser suite is COLLECTED (tests/ui/conftest.py's marking hook): what every item under
tests/ui carries, and when the directory is one work unit instead of spreading over workers."""

from __future__ import annotations

import importlib.util
import re
import sys
import types
from pathlib import Path

import pytest

UI = Path(__file__).resolve().parents[1] / "ui"


def _ui_conftest() -> types.ModuleType:
    """The browser conftest, loaded by path under a name of its own: through the plugin manager
    its hook would only be reachable in runs that collected that directory."""
    name = "_ui_conftest_under_test"
    spec = importlib.util.spec_from_file_location(name, UI / "conftest.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module     # a @dataclass in the module resolves its own module by name
    spec.loader.exec_module(module)
    return module


CONFTEST = _ui_conftest()


class _Item:
    """The two attributes the marking hook reads, and the one it calls."""

    def __init__(self, path: Path):
        self.path = path
        self.fspath = str(path)
        self.markers: list = []

    def add_marker(self, marker) -> None:
        self.markers.append(marker)


def _marked(path: Path) -> dict:
    item = _Item(path)
    CONFTEST.pytest_collection_modifyitems([item])
    return {m.name: m for m in item.markers}


@pytest.mark.parametrize(("endpoint", "group"), [
    (None, None),                              # each worker launches its own: the suite spreads
    ("http://172.30.7.10:9222", CONFTEST.BROWSER_GROUP),   # one shared browser: one work unit
])
def test_a_browser_item_is_grouped_only_when_the_browser_is_shared(monkeypatch, endpoint, group):
    if endpoint:
        monkeypatch.setenv("RSCHED_TEST_CDP", endpoint)
    else:
        monkeypatch.delenv("RSCHED_TEST_CDP", raising=False)
    markers = _marked(UI / "shell" / "test_flows.py")
    assert set(markers) == {"ui", "flaky"} | ({"xdist_group"} if group else set())
    if group:
        assert markers["xdist_group"].args == (group,)


def test_an_item_outside_the_browser_directory_is_left_unmarked():
    assert _marked(UI.parent / "engine" / "loop" / "test_finish_turn.py") == {}


@pytest.mark.parametrize("failure", [
    "browser sidecar http://172.30.7.10:9222 is wedged — it accepts TCP but never attaches",
    "BROWSER_CDP_TOKEN is required to reach the browser sidecar",
    "no local browser: `uv run playwright install chromium`",
    "Timeout (>300.0s) from pytest-timeout.",
])
def test_a_failure_every_attempt_would_repeat_is_not_rerun(failure):
    """Four reruns absorb what does not reproduce. A configuration error is the same on every
    attempt, and a test killed at its ceiling never finished: rerunning those spends the gate's
    deadline on an answer it already has."""
    shield = _marked(UI / "test_flows.py")["flaky"].kwargs
    assert shield["reruns"] == 4
    assert re.search(shield["rerun_except"], failure)
    assert not re.search(shield["rerun_except"], "AssertionError: Locator expected to be visible")


def test_marking_runs_before_xdists_own_group_hook():
    """xdist's worker-side hook turns `xdist_group` into the nodeid suffix its scheduler groups
    on; given an explicit path this conftest is registered first and would run last, and the
    grouping would silently degrade to one unit per test."""
    assert CONFTEST.pytest_collection_modifyitems.pytest_impl["tryfirst"] is True
