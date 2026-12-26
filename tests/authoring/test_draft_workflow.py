"""A workflow pattern drafted by the system model lands in the library only once it lints clean: one repair
round, then a refusal that leaves the library as it was."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from rsched.authoring.draft import FORMAT_SPEC, draft_workflow
from rsched.config import ServerConfig
from rsched.core.actionkinds import KINDS
from system_model import system_model

SEED = Path(__file__).resolve().parents[2] / "library-seed"
GOOD = (SEED / "workflows" / "general-task.py").read_text(encoding="utf-8")


@pytest.fixture
def server(tmp_path) -> ServerConfig:
    """A library of the shipped patterns that a draft may be written into."""
    server = ServerConfig()
    server.libraries_home = tmp_path / "library"
    for kind in ("workflows", "rules", "permissions"):
        shutil.copytree(SEED / kind, server.libraries_home / kind,
                        ignore=shutil.ignore_patterns("__pycache__"))
    return server


def test_a_clean_draft_is_written_under_a_slug_of_its_own(server, monkeypatch):
    """The reply is fenced, and its slug is taken by the shipped pattern."""
    ep = system_model(monkeypatch, "rsched.authoring.draft", ["```python\n" + GOOD + "\n```"])
    spent = []
    slug = draft_workflow(server, "Watch the arxiv feed for new grammar papers",
                                  hint="a poll-and-digest shape", on_usage=spent.append)
    assert slug == "general-task-2"
    written = server.libraries_home / "workflows" / "general-task-2.py"
    assert written.exists() and "META" in written.read_text(encoding="utf-8")
    assert spent == [{"in": 7, "out": 3}]
    prompt = ep.calls[0]["messages"][0]["content"]
    assert "Watch the arxiv feed" in prompt and "SHAPE HINT" in prompt


def test_a_draft_that_fails_lint_is_repaired_once(server, monkeypatch):
    ep = system_model(monkeypatch, "rsched.authoring.draft", ["this is not python at all", GOOD])
    spent = []
    slug = draft_workflow(server, "instruction", on_usage=spent.append)
    assert slug == "general-task-2"
    assert len(ep.calls) == 2 and len(spent) == 2
    fix_prompt = ep.calls[1]["messages"][0]["content"]
    assert "failed lint" in fix_prompt and "this is not python at all" in fix_prompt


def test_a_draft_that_fails_twice_leaves_the_library_as_it_was(server, monkeypatch):
    system_model(monkeypatch, "rsched.authoring.draft", ["garbage one", "garbage two"])
    before = sorted(p.name for p in (server.libraries_home / "workflows").glob("*.py"))
    with pytest.raises(RuntimeError, match="failed lint twice"):
        draft_workflow(server, "instruction")
    after = sorted(p.name for p in (server.libraries_home / "workflows").glob("*.py"))
    assert after == before


def test_the_pattern_format_imports_only_kinds_a_run_can_emit():
    """The drafter copies the format's action-import line, and the lint passes an unknown name on
    it, so a kind no run can emit would be written into every generated pattern."""
    line = FORMAT_SPEC.split("from routine.actions import ", 1)[1].split("\nfrom ", 1)[0]
    named = {name.strip() for name in line.split(",")}
    assert named and named <= set(KINDS), named - set(KINDS)
