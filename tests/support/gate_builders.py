"""The release gate (`deploy/gate/candidate_gate.py`) as a test drives it: loaded fresh by path,
with its evidence under the test's own directory and its stages faked, so what is pinned is the
gate's DECISIONS and never the suite it would run.

`load_gate()` answers a module no other test holds, so a test replaces a seam on it by assignment
and owes no restore; a name the gate only borrows (`gate.subprocess`, `gate.os`) is shared with the
whole process and goes through `monkeypatch`.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import signal
import subprocess
import sys
import time
import types
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

import pytest

#: The checkout these tests sit in: a real tree holding `src/rsched`, which is all `main()` takes.
CHECKOUT = Path(__file__).resolve().parents[2]
GATE_DIR = CHECKOUT / "deploy" / "gate"
#: The lock path is a contract with every other gate caller on the box, so it is pinned as a
#: literal and never read back from the module under test.
GATE_LOCK = "/tmp/rsched-gates.lock"  # noqa: S108 — a box-wide lock, not temp-file handling


@pytest.fixture(name="gate_evidence", autouse=True)
def _gate_evidence(monkeypatch, tmp_path) -> Path:
    """Where every `main()` call of the importing module writes its evidence; the signal handlers
    a spawning mode installs are put back. Without it the gate would write, and PRUNE, the
    checkout's real evidence and leave its reaper as the test worker's SIGTERM handler."""
    evidence = tmp_path / "gate-evidence"
    evidence.mkdir()
    monkeypatch.setenv("AUDIT_GATE_EVIDENCE", str(evidence))
    held = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGINT)}
    yield evidence
    for sig, handler in held.items():
        signal.signal(sig, handler)


def load_script(name: str) -> types.ModuleType:
    """One script of `deploy/gate/` as a module of its own."""
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", GATE_DIR / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_gate() -> types.ModuleType:
    return load_script("candidate_gate")


def run_main(gate, *argv: str) -> int:
    """`main()` over an argv: its exit code, returned or raised as SystemExit (how a call-shape
    error leaves)."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sys, "argv", ["candidate_gate", *map(str, argv)])
        try:
            return gate.main()
        except SystemExit as exc:
            return exc.code


def stage(label: str, *, exit_code: int = 0, failed=(), **fields) -> dict:
    """A stage verdict in the shape `_pytest` returns, green unless told otherwise."""
    return {"stage": label, "exit_code": exit_code, "timed_out": False, "seconds": 1.0,
            "failed": list(failed), "unfinished": [], "log": "", "progress": "", **fields}


class Released(NamedTuple):
    """What one faked release decided, and every pytest call it made on the way."""

    verdict: str
    calls: list[dict]
    flaky: list[str]
    real: list[str]

    @property
    def labels(self) -> list[str]:
        return [call["label"] for call in self.calls]


def release(gate, results: dict[str, dict], *, first: str = "fast", budget: int = 4000,
            quality: dict | None = None, lock_wait: int | None = None) -> Released:
    """`_release` with its stages faked: `results` maps the label `_pytest` is called with to the
    stage it returns, so a test states what the suite did and reads what the gate decided."""
    calls = []

    # the signature MIRRORS production's, so a new argument breaks this double instead of
    # being swallowed by a catch-all and left unpinned
    def fake_pytest(root, env, evidence, stamp, label, deadline, extra, python,
                    lock_wait=None, prelude=0):
        calls.append({"label": label, "extra": list(extra), "lock_wait": lock_wait,
                      "deadline": deadline, "prelude": prelude})
        return results[label]

    gate._pytest = fake_pytest
    gate._quality = lambda root, env, python: quality or stage("quality")
    gate._sidecar_preflight = lambda *a, **k: (0, "sidecar ok")
    nowhere = Path("/nonexistent")
    verdict, _stages, flaky, real = gate._release(nowhere, {}, nowhere, "stamp", first, budget,
                                                  "python", lock_wait)
    return Released(verdict, calls, flaky, real)


class EndedProcess:
    """A Popen that has already exited, with a pid no signal reaches."""

    pid, returncode = 999_999, 0

    def wait(self, timeout=None):
        return 0


class SleepingProcess:
    """A process that exits after `exits_after` seconds of its own. `die()` is what a delivered
    signal does to it, so a test of the kill path does not sit out the rest of a wedge."""

    pid = -1

    def __init__(self, exits_after: float):
        self._at = time.monotonic() + exits_after

    def die(self) -> None:
        self._at = time.monotonic()

    def wait(self, timeout=None):
        left = self._at - time.monotonic()
        if timeout is not None and timeout < left:
            time.sleep(max(0, timeout))
            raise subprocess.TimeoutExpired("fake", timeout)
        time.sleep(max(0, left))
        return 0


def catch_popen(gate, monkeypatch) -> list[list[str]]:
    """Every command the gate would have started, started as an `EndedProcess` instead."""
    sent: list[list[str]] = []

    def popen(cmd, **kwargs):
        sent.append(list(cmd))
        return EndedProcess()

    monkeypatch.setattr(gate.subprocess, "Popen", popen)
    return sent


def git(repo: Path, *words: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *words], capture_output=True, text=True,
                          check=True, timeout=60).stdout.strip()


def gate_tree(root: Path) -> Path:
    """A throwaway repository the gate accepts as its ROOT: a clean `main` holding `src/rsched`."""
    (root / "src" / "rsched").mkdir(parents=True)
    (root / "src" / "rsched" / "__init__.py").write_text('__version__ = "0.0.0"\n')
    git(root, "init", "--quiet", "--initial-branch=main")
    git(root, "config", "user.email", "t@t")
    git(root, "config", "user.name", "t")
    commit_all(root, "one")
    return root


def commit_all(repo: Path, message: str) -> None:
    git(repo, "add", "-A")
    git(repo, "commit", "--quiet", "-m", message)


def gated(gate, evidence: Path, repo: Path, *argv: str,
          during: Callable[[], object] | None = None) -> tuple[int, dict]:
    """One gate mode over `repo` through `main()` with every stage faked green and `during`
    called inside the first stage that runs: (exit code, what the result file says)."""
    pending = [during] if during else []

    def fake(label):
        while pending:
            pending.pop()()
        return stage(label)

    gate._quality = lambda root, env, python: fake("quality")
    gate._pytest = lambda root, env, evidence, stamp, label, *rest, **kw: fake(label)
    gate._sidecar_preflight = lambda *a, **k: (0, "sidecar ok")
    with contextlib.redirect_stdout(io.StringIO()):
        code = run_main(gate, str(repo), *argv, "--python", sys.executable)
    [result] = evidence.glob("*.result.json")
    summary = json.loads(result.read_text())
    result.unlink()
    return code, summary


#: A `git` that never answers and records the signal that ended it. SIGKILL leaves no record.
HANGING_GIT = """#!/bin/sh
trap 'echo TERM >> "$GIT_SIGNALS"; exit 143' TERM
sleep 30 &
wait
"""


def hang_git(tmp_path: Path, monkeypatch) -> Callable[[], list[str]]:
    """Put `HANGING_GIT` first on the PATH; the answer reads the signals that ended it."""
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "git").write_text(HANGING_GIT)
    (fake / "git").chmod(0o755)
    monkeypatch.setenv("PATH", str(fake), prepend=":")
    monkeypatch.setenv("GIT_SIGNALS", str(tmp_path / "signals"))
    return lambda: (tmp_path / "signals").read_text().split()
