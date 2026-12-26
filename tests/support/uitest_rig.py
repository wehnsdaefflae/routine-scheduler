"""The uitest runner's rig: the spool it reads, a fake python it drives, and one drive of it."""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "deploy" / "uitest"))
import protocol
import runner


def make_spool(tmp_path: Path, monkeypatch) -> Path:
    """A spool under a fake checkout, named in the environment, with a live runner heartbeat.
    A builder, not a fixture: each module wraps it in its own `spool` fixture, because a test
    taking an IMPORTED fixture reads to ruff as a redefinition."""
    checkout = tmp_path / "checkout"
    root = checkout / ".uitest-jobs"
    root.mkdir(parents=True)
    monkeypatch.setenv(protocol.SPOOL_ENV, str(root))
    monkeypatch.chdir(checkout)
    (root / protocol.HEARTBEAT).touch()
    return root


def drive(root: Path, job: Path, running=None, timeout=30.0) -> dict:
    """Step the runner until `job` has an exit code."""
    running = {} if running is None else running
    ends = time.monotonic() + timeout
    while not (job / "exit").exists():
        assert time.monotonic() < ends, (job / "log").read_text()
        runner.step(root, running)
        time.sleep(0.05)
    return running


def python_argv(code: str) -> list[str]:
    """The command line of a job that runs `code`."""
    return [sys.executable, "-c", code]
