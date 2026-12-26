"""tests/policy runs first and its first red ends the session (tests/support/policy_first.py),
driven as real pytest sessions over a small suite: serially, and under xdist, where the worker
that failed, its neighbours and the controller all have to stop."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.slow

SUPPORT = Path(__file__).resolve().parents[1] / "support"
CONFTEST = """
from policy_first import PolicyFirst
def pytest_configure(config):
    config.pluginmanager.register(PolicyFirst(config))
"""
#: Each test leaves its name behind, so what RAN is read off the disk and not off a summary.
ORDINARY = """
import pathlib, time, pytest
@pytest.mark.parametrize("n", range(60))
def test_ordinary(n):
    time.sleep(0.05)
    with open(pathlib.Path(__file__).parent / "ran", "a") as f: f.write(f"ordinary-{n}\\n")
"""
POLICY = """
import pathlib
def test_scan():
    with open(pathlib.Path(__file__).parents[1] / "ran", "a") as f: f.write("policy\\n")
    assert %s
def test_other_scan(): pass
"""


def _suite(root: Path, *, passes: bool) -> None:
    (root / "tests" / "policy").mkdir(parents=True)
    (root / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (root / "tests" / "conftest.py").write_text(CONFTEST, encoding="utf-8")
    (root / "tests" / "test_a.py").write_text(ORDINARY, encoding="utf-8")
    (root / "tests" / "policy" / "test_p.py").write_text(POLICY % passes, encoding="utf-8")


def _run(root: Path, *args: str) -> tuple[subprocess.CompletedProcess, list[str]]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_")}
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *args],
                          cwd=root, env={**env, "PYTHONPATH": str(SUPPORT)}, text=True,
                          capture_output=True, timeout=120, check=False)
    ran = root / "tests" / "ran"
    return done, ran.read_text(encoding="utf-8").split() if ran.exists() else []


@pytest.mark.parametrize("workers", ["0", "2"])
def test_a_policy_red_ends_the_session_and_says_what_did_not_run(tmp_path, workers):
    """Exit 2, an interrupted session: exit 1 would claim the rest of the suite had a verdict."""
    _suite(tmp_path, passes=False)
    done, ran = _run(tmp_path, "-n", workers, "--dist", "worksteal")
    assert done.returncode == 2, done.stdout + done.stderr
    assert "tests/policy/test_p.py::test_scan" in done.stdout
    assert "the rest of the suite did not run" in done.stdout
    assert "policy" in ran
    assert len(ran) < 40, "the other worker drained its queue instead of stopping"


def test_a_green_policy_stage_runs_first_and_the_rest_after_it(tmp_path):
    _suite(tmp_path, passes=True)
    done, ran = _run(tmp_path, "-n", "0")
    assert done.returncode == 0, done.stdout
    assert ran == ["policy", *(f"ordinary-{n}" for n in range(60))]


def test_a_rerun_by_node_id_reaches_every_test_it_names(tmp_path):
    """The gate calls a failure its serial re-run did not repeat a flake, so a policy red there
    must not keep the other named tests from running."""
    _suite(tmp_path, passes=False)
    done, ran = _run(tmp_path, "-n", "0", "tests/policy/test_p.py::test_scan",
                     "tests/test_a.py::test_ordinary[7]")
    assert done.returncode == 1, done.stdout
    assert ran == ["policy", "ordinary-7"]


def test_a_policy_only_selection_reports_every_red_it_has(tmp_path):
    _suite(tmp_path, passes=False)
    done, _ran = _run(tmp_path, "-n", "0", "tests/policy")
    assert done.returncode == 1
    assert "1 failed, 1 passed" in done.stdout
