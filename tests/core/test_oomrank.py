"""An engine process ranks itself first for the OOM killer, so a memory cgroup that runs out
takes a run and never the daemon holding every run (rsched/core/oomrank.py)."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from rsched.cli import run
from rsched.core import oomrank


def test_it_writes_the_kernel_maximum(tmp_path):
    adj = tmp_path / "oom_score_adj"
    adj.write_text("0\n")
    assert oomrank.mark_run_expendable(adj) == ""
    assert adj.read_text() == "1000\n"


#: One daemon-like process starting one run-like process, which ranks itself and starts a child.
TREE = """\
import subprocess, sys
from pathlib import Path
from rsched.core import oomrank
own = "import pathlib; print(pathlib.Path('/proc/self/oom_score_adj').read_text().strip())"
assert oomrank.mark_run_expendable() == ""
print(Path("/proc/self/oom_score_adj").read_text().strip(), flush=True)
subprocess.run([sys.executable, "-c", own], check=True)
"""


def test_a_run_and_everything_it_starts_outrank_the_process_that_started_it():
    """The kernel takes the highest score of the memory cgroup, and only the run's tree has it.
    A jail withholds `/proc`, so inside one there is no score to raise."""
    own = Path("/proc/self/oom_score_adj")
    try:
        before = own.read_text()
        own.write_text(before)
    except OSError as exc:
        pytest.skip(f"no OOM score to write here: {exc}")
    tree = subprocess.run([sys.executable, "-c", TREE], capture_output=True, text=True, check=True)
    assert tree.stdout.split() == ["1000", "1000"]
    assert own.read_text() == before          # ranking a run leaves its starter's score alone


def test_a_refused_write_is_reported_not_raised(tmp_path):
    problem = oomrank.mark_run_expendable(tmp_path / "missing" / "oom_score_adj")
    assert "OOM score" in problem and "daemon" in problem


def test_engine_run_ranks_itself_before_anything_else(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(oomrank, "mark_run_expendable", lambda: calls.append(1) or "")
    args = SimpleNamespace(config=str(tmp_path / "absent.yaml"), homes="x")
    assert run.cmd_engine_run(args) == 2          # refused at the config check …
    assert calls == [1]                           # … which the rank already preceded
