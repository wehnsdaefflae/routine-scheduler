"""What the root conftest does before a session collects and after it ends: it refuses to start as
evidence about another tree, distributes browser tests by group, and names the browser suite when
it did not run (tests/support/session_hooks.py)."""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

import pytest

import session_hooks
from policy_first import PolicyFirst


def _config(dist: str, markexpr: str, **more):
    return types.SimpleNamespace(
        option=types.SimpleNamespace(dist=dist, markexpr=markexpr, loadgroup=False), **more)


# ---- whose evidence a session is ----------------------------------------------------------

def test_a_session_on_this_trees_code_and_interpreter_starts():
    session_hooks.refuse_foreign_evidence()


def test_an_rsched_imported_from_another_checkout_is_refused(monkeypatch, tmp_path):
    """A worktree run without `PYTHONPATH=<tree>/src` would test the main checkout; the refusal
    names where it imported from and the PYTHONPATH that fixes it."""
    foreign = tmp_path / "main" / "src" / "rsched" / "__init__.py"
    monkeypatch.setitem(sys.modules, "rsched", types.SimpleNamespace(__file__=str(foreign)))
    with pytest.raises(pytest.exit.Exception) as refused:
        session_hooks.refuse_foreign_evidence()
    assert "PYTHONPATH=" in str(refused.value) and str(foreign.parent) in str(refused.value)


def test_another_python_than_the_engines_is_refused(monkeypatch):
    monkeypatch.setattr(session_hooks, "PINNED_PYTHON", "3.0")
    with pytest.raises(pytest.exit.Exception, match=r"the engine on 3\.0 .*uv sync"):
        session_hooks.refuse_foreign_evidence()


# ---- how a selection is distributed -------------------------------------------------------

@pytest.mark.parametrize(("dist", "markexpr", "expected"), [
    ("worksteal", "not ui", "worksteal"),   # the fast suite keeps its own scheduler
    ("worksteal", "", "loadgroup"),         # everything: what ships a release
    ("worksteal", "ui", "loadgroup"),       # the browser suite alone
    ("no", "", "no"),                       # `-n0`: nothing to distribute
])
def test_a_browser_selection_distributes_by_group(dist, markexpr, expected):
    config = _config(dist, markexpr)
    session_hooks.configure(config)
    assert config.option.dist == expected
    assert config.option.loadgroup is False


def test_a_worker_is_told_to_write_the_group_into_the_nodeid():
    """A worker re-parses the command line, so the controller's `--dist loadgroup` never reaches
    it and the hook that suffixes the nodeid reads `loadgroup`: without it the grouping is a
    silent no-op."""
    config = _config("no", "", workerinput={})
    session_hooks.configure(config)
    assert config.option.loadgroup is True
    assert config.option.dist == "no"    # a worker runs what it is handed


# ---- what a session says at its end -------------------------------------------------------

class _Reporter:
    def __init__(self, markexpr: str):
        self.config = _config("worksteal", markexpr)
        self.lines: list[str] = []

    def write_sep(self, _sep, title, **_kw) -> None:
        self.lines.append(title)

    def write_line(self, line, **_kw) -> None:
        self.lines.append(line)


@pytest.mark.parametrize(("markexpr", "static_dirty", "said"), [
    ("not ui", False, ["the browser suite did not run", "docker compose exec uitest"]),
    ("not ui", True, ["the browser suite did not run", "static/ HAS UNCOMMITTED CHANGES"]),
    ("", True, []),
    ("ui", True, []),
])
def test_a_browser_suite_that_did_not_run_is_named_with_how_to_run_it(
        monkeypatch, markexpr, static_dirty, said):
    """A suite that silently does not run reads exactly like a suite that passes."""
    monkeypatch.setattr(session_hooks, "_static_is_dirty", lambda: static_dirty)
    reporter = _Reporter(markexpr)
    session_hooks.name_the_unrun_browser_suite(reporter)
    text = "\n".join(reporter.lines)
    assert [s for s in said if s not in text] == [], text
    assert bool(said) == bool(text)
    assert ("UNCOMMITTED" in text) is (static_dirty and bool(said))


# ---- the conftest hands pytest these functions --------------------------------------------

def test_the_root_conftest_wires_every_hook(monkeypatch):
    """Without its hook, each function above is inert. The conftest is loaded by path under a
    name of its own: nothing imports it as a module."""
    target = Path(__file__).resolve().parents[1] / "conftest.py"
    spec = importlib.util.spec_from_file_location("_root_conftest_under_test", target)
    conftest = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(conftest)
    called = []
    monkeypatch.setattr(session_hooks, "configure", called.append)
    monkeypatch.setattr(session_hooks, "name_the_unrun_browser_suite", called.append)
    monkeypatch.setattr("browsersource.auto_workers", lambda cores, expr: (cores, expr))
    monkeypatch.setattr("os.cpu_count", lambda: 12)
    config = types.SimpleNamespace(pluginmanager=types.SimpleNamespace(register=called.append))
    conftest.pytest_configure(config)
    conftest.pytest_terminal_summary("the reporter")
    assert (called[0], called[2]) == (config, "the reporter")
    assert isinstance(called[1], PolicyFirst)
    called[1].pytest_unconfigure()
    assert conftest.pytest_xdist_auto_num_workers(_config("no", "not ui")) == (12, "not ui")
