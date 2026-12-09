"""F946: a session importing `rsched` from another checkout — a worktree run without
`PYTHONPATH=<tree>/src`, whose venv pins the MAIN checkout — is refused before it collects,
naming where it imported from and the PYTHONPATH that fixes it; this tree's own import passes."""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

import conftest


def test_a_foreign_rsched_is_refused_and_this_trees_passes(monkeypatch, tmp_path):
    conftest._refuse_foreign_evidence()                  # the import this session runs on
    monkeypatch.setitem(sys.modules, "rsched",
                        SimpleNamespace(__file__=str(tmp_path / "main" / "src" / "rsched" /
                                                     "__init__.py")))
    with pytest.raises(pytest.exit.Exception) as refused:
        conftest._refuse_foreign_evidence()
    assert "PYTHONPATH=" in str(refused.value) and str(tmp_path / "main") in str(refused.value)
