"""The tool gates over the FULL repo, run as tests so that one pytest run is the whole commit gate:
ruff, mypy, dead code (vulture) and the lock file. A tool that is missing FAILS its gate."""

import subprocess
import sys

import pytest

from helpers import tool
from tree_index import ROOT


def _gate(name: str, *args: str) -> None:
    exe = tool(name)
    if exe is None:
        # never a skip: every consumer of this suite reads a skip as a pass
        pytest.fail(f"{name} is not on PATH or beside {sys.executable} — the commit gate "
                    f"cannot run, and a gate that cannot run must not report success")
    proc = subprocess.run([exe, *args], cwd=ROOT, capture_output=True,
                          text=True, timeout=600, check=False)
    if proc.returncode != 0:
        tail = (proc.stdout + proc.stderr).strip()[-4000:]
        pytest.fail(f"{name} {' '.join(args)} failed (exit {proc.returncode}) — the commit gate "
                    f"is RED on the FULL repo:\n{tail}")


def test_ruff_clean():
    _gate("ruff", "check")


def test_mypy_clean():
    _gate("mypy")


def test_vulture_clean():
    """Dead code — symbols defined, exported and referenced by nothing, which ruff cannot see
    because each file is locally consistent. `src`, the tests, the gate's scripts and the
    machine's two sides are scanned together: a seam only its test uses is alive."""
    _gate("vulture", "src", "tests", "deploy/gate", "deploy/machine", "--min-confidence", "60")


def test_uv_lock_matches_pyproject():
    """A dependency added to `pyproject.toml` and never re-locked installs NOTHING on the next
    container rebuild, which syncs from `uv.lock`; the live venv may still hold it from a hand
    install. `--offline` compares the recorded requirements and never resolves anything."""
    _gate("uv", "lock", "--check", "--offline")


def test_the_gate_runs_when_its_tool_is_only_beside_the_interpreter(monkeypatch):
    """The engine image's PATH carries none of the tools; only `uv run` prepends the venv's bin, so
    an absolute-interpreter run would find nothing. Returning at all is the proof, because a tool
    the gate cannot find fails it."""
    monkeypatch.setenv("PATH", "")
    _gate("ruff", "--version")


def test_a_missing_tool_fails_the_gate_instead_of_skipping(monkeypatch):
    """A skip reads as a pass in every consumer of this suite."""
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(sys, "executable", "/nonexistent/python")
    with pytest.raises(pytest.fail.Exception, match="the commit gate"):
        _gate("ruff", "--version")
