"""What the root conftest's pytest hooks DO, as functions a test can import and call: refuse a
session that is no evidence about this tree, wait for memory and pick the distribution, and name
the browser suite a run left out. The conftest holds the hooks themselves, one line each.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

import memgate

ROOT = Path(__file__).resolve().parents[2]

#: The interpreter the engine image runs, pinned for the host by `.python-version`;
#: tests/policy/test_python_pin.py keeps the two in step.
PINNED_PYTHON = (ROOT / ".python-version").read_text(encoding="utf-8").strip()


def refuse_foreign_evidence() -> None:
    """End a session on another minor version, or one importing `rsched` from ANOTHER checkout:
    neither says anything about this tree. The venv's editable path pins the MAIN checkout, so a
    worktree without `PYTHONPATH=<tree>/src` would test main and report it as its own.
    """
    running = f"{sys.version_info.major}.{sys.version_info.minor}"
    if running != PINNED_PYTHON:
        pytest.exit(f"the tests run on Python {running}, the engine on {PINNED_PYTHON} "
                    "(.python-version): `uv sync` rebuilds the venv on the pinned version",
                    returncode=4)
    loaded, src = Path(sys.modules["rsched"].__file__ or "").resolve(), ROOT / "src"
    if not loaded.is_relative_to(src):
        pytest.exit(f"`rsched` is imported from {loaded.parent}, not from this tree's {src}: "
                    f"run with PYTHONPATH={src}", returncode=4)


def configure(config) -> None:
    """Refuse foreign evidence, hold the controller until its selection fits in memory, and
    distribute by GROUP whenever browser tests are in the selection."""
    refuse_foreign_evidence()
    markexpr = (getattr(config.option, "markexpr", "") or "").replace("  ", " ")
    if memgate.should_wait(config):          # the controller waits; workers and stubs do not
        memgate.wait_for_config(config, markexpr)
    if "not ui" in markexpr:
        return
    if hasattr(config, "workerinput"):
        config.option.loadgroup = True   # a worker's own `dist` is always "no"
        return
    if getattr(config.option, "dist", "no") == "no":
        return                           # `-n0`: nothing to distribute
    config.option.dist = "loadgroup"


def _static_is_dirty() -> bool:
    """Does the working tree carry an uncommitted change under `static/`?"""
    try:
        out = subprocess.run(["git", "status", "--porcelain", "--", "static"], cwd=ROOT,
                             capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return bool(out.stdout.strip())


def name_the_unrun_browser_suite(terminalreporter) -> None:
    """After a run that deselected the browser suite, say so and how to run it."""
    expr = getattr(terminalreporter.config.option, "markexpr", "") or ""
    if "not ui" not in expr.replace("  ", " "):
        return
    w = terminalreporter
    w.write_sep("-", "the browser suite did not run")
    w.write_line('  -m ui   the browser suite      -m ""   everything, which ships a release')
    # Beside the daemon a browser suite shares its memory cgroup, and the OOM killer takes the
    # DAEMON — hence the container of its own.
    w.write_line("  Both launch a browser per worker, so they run in the `uitest` container, in a")
    w.write_line("  memory cgroup of their own — never in the engine container, beside the daemon:")
    w.write_line("    docker compose exec uitest /opt/rsched-venv/bin/python -m pytest -q -m ui")
    if _static_is_dirty():
        w.write_line("")
        w.write_line("  static/ HAS UNCOMMITTED CHANGES and none of them were exercised.",
                     yellow=True, bold=True)
