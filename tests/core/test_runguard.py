"""The run guard: the process above the engine that ends what a run leaves behind
(`core/runguard.py`). Each case runs a stand-in engine in a process of its own, because the
guard splits the process that calls it.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from helpers import pid_alive

#: A stand-in engine under a guard. It leaves `sleep 300` behind the way a util leaves a server —
#: started by a command that exits, in a session of its own — records its pid, then ends as
#: `argv[2]` says: an exit code, `kill` (SIGKILL to itself) or `term` (exit 0 on SIGTERM).
_ENGINE = """
import os, signal, subprocess, sys, time
from rsched.core import runguard

code = runguard.stand_guard()
if code is not None:
    sys.exit(code)
pidfile, ending = sys.argv[1], sys.argv[2]
subprocess.run(["bash", "-c", f"setsid sleep 300 & echo $! > {pidfile}.part"], check=True)
os.replace(pidfile + ".part", pidfile)
if ending == "kill":
    os.kill(os.getpid(), signal.SIGKILL)
if ending == "term":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    open(pidfile + ".ready", "w").close()
    time.sleep(60)
sys.exit(int(ending))
"""

#: A stand-in engine that orphans a process which exits at once, and reports whether anything
#: collected it: a zombie keeps its `/proc` entry until its parent does.
_REAPED = """
import os, subprocess, sys, time
from rsched.core import runguard

code = runguard.stand_guard()
if code is not None:
    sys.exit(code)
out = subprocess.run(["bash", "-c", "setsid true & echo $!"], check=True, capture_output=True)
orphan = int(out.stdout)
deadline = time.monotonic() + 5
while os.path.exists(f"/proc/{orphan}") and time.monotonic() < deadline:
    time.sleep(0.02)
sys.exit(7 if os.path.exists(f"/proc/{orphan}") else 0)
"""


def _until(check, limit: float = 10.0) -> None:
    deadline = time.monotonic() + limit
    while not check():
        assert time.monotonic() < deadline, "the stand-in engine never got there"
        time.sleep(0.02)


def _engine(tmp_path: Path, ending: str) -> tuple[subprocess.Popen[bytes], Path]:
    pidfile = tmp_path / "sleeper.pid"
    proc = subprocess.Popen([sys.executable, "-c", _ENGINE, str(pidfile), ending],
                            start_new_session=True)
    return proc, pidfile


def _sleeper(pidfile: Path) -> int:
    _until(pidfile.exists)
    return int(pidfile.read_text(encoding="utf-8"))


def test_what_the_engine_left_running_is_gone_when_the_guard_exits(tmp_path: Path):
    """The guard answers with the engine's own exit code, and only once the process the engine
    left in another session has been ended.
    """
    proc, pidfile = _engine(tmp_path, "3")
    assert proc.wait(timeout=30) == 3
    assert not pid_alive(_sleeper(pidfile))


def test_an_engine_killed_outright_is_cleaned_up_after_and_reads_as_killed(tmp_path: Path):
    """The engine had no chance to do anything, so the guard does it, and then dies the same
    death: the spawner tells a killed engine by its wait status.
    """
    proc, pidfile = _engine(tmp_path, "kill")
    assert proc.wait(timeout=30) == -signal.SIGKILL
    assert not pid_alive(_sleeper(pidfile))


def test_a_sigterm_to_the_group_stops_the_engine_and_not_the_guard(tmp_path: Path):
    """The spawner signals the whole group. Were the guard to die of it, nothing would be left
    to end what the engine leaves on its way out.
    """
    proc, pidfile = _engine(tmp_path, "term")
    sleeper = _sleeper(pidfile)
    _until(Path(f"{pidfile}.ready").exists)
    os.killpg(proc.pid, signal.SIGTERM)
    assert proc.wait(timeout=30) == 0
    assert not pid_alive(sleeper)


def test_an_orphan_that_exits_during_the_run_is_collected(tmp_path: Path):
    """An adopted orphan nobody collects stays a zombie, and a zombie still counts as a member
    of its process group.
    """
    assert subprocess.run([sys.executable, "-c", _REAPED], cwd=tmp_path, timeout=30,
                          check=False).returncode == 0
