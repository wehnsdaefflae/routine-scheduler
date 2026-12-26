"""One util run through uv: its exit and both streams, the jail around the whole call tree, the directory
and the deadline it is given, where its dependencies are installed, and what a timeout ends."""

import os
import time
from pathlib import Path

import pytest

from helpers import needs_uv
from rsched.execution import process, utils_run
from rsched.sandbox import sandbox
from rsched.utils import catalog, library

pytestmark = needs_uv

OFF = sandbox.SandboxPolicy(mode="off")
PERMISSIVE = sandbox.SandboxPolicy(mode="permissive")


ADDER = '''# /// script
# dependencies = []
# ///
"""adder — add two integers. usage: gu adder A B [--json]"""
import argparse, json, sys

def run(a, b):
    return a + b

def selftest():
    assert run(2, 3) == 5, "adder broken"
    print("selftest: ok", file=sys.stderr)
    return 0

def main():
    p = argparse.ArgumentParser(prog="gu adder")
    p.add_argument("a", nargs="?", type=int); p.add_argument("b", nargs="?", type=int)
    p.add_argument("--json", action="store_true"); p.add_argument("--selftest", action="store_true")
    args = p.parse_args()
    if args.selftest:
        return selftest()
    result = run(args.a, args.b)
    print(json.dumps({"sum": result}) if args.json else result)
    return 0

if __name__ == "__main__":
    sys.exit(main())
'''


# composes with adder via the `gu` dispatcher (utils_home is on PATH when a util runs)
DOUBLER = '''# /// script
# dependencies = []
# ///
"""doubler — double N by calling the adder util. usage: gu doubler N [--json]"""
import argparse, json, subprocess, sys

def run(n):
    out = subprocess.run(["gu", "adder", str(n), str(n), "--json"], capture_output=True, text=True)
    return json.loads(out.stdout)["sum"]

def selftest():
    assert run(4) == 8, "doubler broken"
    print("selftest: ok", file=sys.stderr)
    return 0

def main():
    p = argparse.ArgumentParser(prog="gu doubler")
    p.add_argument("n", nargs="?", type=int)
    p.add_argument("--json", action="store_true"); p.add_argument("--selftest", action="store_true")
    args = p.parse_args()
    if args.selftest:
        return selftest()
    r = run(args.n)
    print(json.dumps({"double": r}) if args.json else r)
    return 0

if __name__ == "__main__":
    sys.exit(main())
'''


@pytest.mark.slow     # waits for two util runs through uv
def test_write_run_selftest_and_catalog(tmp_path):
    home = tmp_path / "utils-home"
    library.ensure_library(home)
    library.write_util_file(home, "adder", ADDER)

    ok, out = utils_run.selftest(home, "adder", policy=OFF)
    assert ok, out
    code, stdout, _ = utils_run.run_util(home, "adder", ["2", "3", "--json"], policy=OFF)
    assert code == 0 and '"sum": 5' in stdout
    listing = catalog.catalog_text(home)
    assert "adder — add two integers." in listing


@pytest.mark.slow     # waits for a util run through uv
def test_failed_selftest_surfaces_exit_and_both_streams(tmp_path):
    """A failed selftest carries the exit code plus BOTH streams, or its author repairs it blind."""
    home = tmp_path / "utils-home"
    library.ensure_library(home)
    body = '''# /// script
# dependencies = []
# ///
"""failer — fails its selftest on both streams. usage: gu failer
tags: test"""
import sys
if "--selftest" in sys.argv:
    print("stdout-detail: the assertion that failed")
    print("stderr-traceback: AssertionError", file=sys.stderr)
    sys.exit(4)
print("ok")
'''
    library.write_util_file(home, "failer", body)
    ok, out = utils_run.selftest(home, "failer", policy=OFF)
    assert ok is False
    assert "exit 4" in out                       # the exit code is surfaced…
    assert "stdout-detail: the assertion that failed" in out   # …stdout is NOT hidden…
    assert "stderr-traceback: AssertionError" in out           # …and stderr is present


def test_selftest_prewarms_deps_for_net_outbound(tmp_path, monkeypatch):
    """A `net: outbound` util's dependency install happens before the selftest's clock starts."""
    home = tmp_path / "utils-home"
    library.ensure_library(home)
    outbound = ADDER.replace('usage: gu adder A B [--json]"""',
                             'usage: gu adder A B [--json]\nnet: outbound"""')
    library.write_util_file(home, "adder", outbound)
    prewarmed: list[str] = []
    monkeypatch.setattr(utils_run, "prewarm_script_deps",
                        lambda script, policy, _home, **_kw: prewarmed.append(script))
    monkeypatch.setattr(utils_run, "run_util", lambda *a, **k: (0, "", "selftest: ok"))
    ok, _out = utils_run.selftest(home, "adder", policy=OFF)
    assert ok
    assert len(prewarmed) == 1 and prewarmed[0].endswith("adder/main.py")


def test_selftest_leaves_prewarm_to_run_util_for_net_none(tmp_path, monkeypatch):
    """`run_util` already prewarms a `net: none` util, so the selftest adds no second install."""
    home = tmp_path / "utils-home"
    library.ensure_library(home)
    none_net = ADDER.replace('usage: gu adder A B [--json]"""',
                             'usage: gu adder A B [--json]\nnet: none"""')
    library.write_util_file(home, "adder", none_net)
    prewarmed: list[str] = []
    monkeypatch.setattr(utils_run, "prewarm_script_deps",
                        lambda script, policy, _home, **_kw: prewarmed.append(script))
    monkeypatch.setattr(utils_run, "run_util", lambda *a, **k: (0, "", "selftest: ok"))
    ok, _out = utils_run.selftest(home, "adder", policy=OFF)
    assert ok
    assert prewarmed == []                        # run_util owns the net:none prewarm


@pytest.mark.slow     # waits for two chained util runs through uv
def test_util_composition(tmp_path):
    """The whole chain, uv to doubler to gu to adder, runs inside the real jail where the kernel has
    one."""
    home = tmp_path / "utils-home"
    library.ensure_library(home)
    library.write_util_file(home, "adder", ADDER)
    library.write_util_file(home, "doubler", DOUBLER)
    ok, out = utils_run.selftest(home, "doubler", policy=PERMISSIVE)
    assert ok, out
    code, stdout, _ = utils_run.run_util(home, "doubler", ["4", "--json"], policy=PERMISSIVE)
    assert code == 0 and '"double": 8' in stdout


def test_run_missing_and_invalid(tmp_path):
    home = tmp_path / "utils-home"
    library.ensure_library(home)
    code, _, err = utils_run.run_util(home, "ghost", [], policy=OFF)
    assert code == 2 and "no util named" in err
    code, _, err = utils_run.run_util(home, "Bad Name", [], policy=OFF)
    assert code == 2 and "invalid util name" in err


@pytest.mark.slow     # waits for a three second deadline
def test_run_util_timeout_kills_grandchildren(tmp_path):
    """`uv run` starts the script as a grandchild that a plain kill would leave alive, holding the
    pipes open and blocking the turn. Ended with its group, the call returns promptly, the tree is
    dead, and what it printed is kept."""
    home = tmp_path / "utils-home"
    library.ensure_library(home)
    pidfile = tmp_path / "grandchild.pid"
    sleeper = f'''# /// script
# dependencies = []
# ///
"""sleeper — sleeps forever. usage: gu sleeper"""
import pathlib, sys, time
if "--selftest" in sys.argv:
    print("selftest: ok"); sys.exit(0)
print("diagnostic-before-hang", flush=True)
pathlib.Path({str(pidfile)!r}).write_text(str(__import__("os").getpid()))
time.sleep(120)
'''
    library.write_util_file(home, "sleeper", sleeper)
    start = time.monotonic()
    code, out, err = utils_run.run_util(home, "sleeper", [], timeout=3, policy=OFF)
    elapsed = time.monotonic() - start
    # POSITIVE, and the same code the script and shell kinds use: a negative status is
    # "killed by signal N", which is what `util_killed` in the health stream reports.
    assert code == process.TIMEOUT_EXIT == 124 and "timed out" in err
    assert "diagnostic-before-hang" in out
    assert elapsed < 30, f"run_util blocked {elapsed:.0f}s past its timeout"
    # the grandchild (the uv-run python script) must be dead, not just the direct child.
    # "Dead" includes an unreaped ZOMBIE: where pid 1 reaps no orphan, signal 0 still reaches it.
    def _dead(pid: int) -> bool:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        try:
            stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
            return stat.rsplit(") ", 1)[1].split()[0] == "Z"
        except (OSError, IndexError):
            return True   # /proc entry vanished between the two checks
    if pidfile.exists():
        pid = int(pidfile.read_text())
        for _ in range(50):   # a SIGKILL after the grace is async — give the kernel a moment
            if _dead(pid):
                break
            time.sleep(0.1)
        else:
            raise AssertionError(f"grandchild {pid} survived the timeout kill")

PWD_UTIL = '''# /// script
# dependencies = []
# ///
"""pwd-util — print the current working directory. usage: gu pwd-util [--selftest]
tags: test
net: none
fs: roots
"""
import os, sys
if "--selftest" in sys.argv:
    print("selftest: ok", file=sys.stderr); sys.exit(0)
print(os.getcwd())
'''


@pytest.mark.slow     # waits for two util runs through uv
def test_run_util_cwd_routes_to_given_dir(tmp_path):
    """A run's util starts in the ROUTINE's directory, so a relative path means what it means to
    `read_file`; with no directory given it starts in the library home."""
    home = tmp_path / "utils-home"
    library.ensure_library(home)
    library.write_util_file(home, "pwd-util", PWD_UTIL)
    routine_dir = tmp_path / "a-routine"
    routine_dir.mkdir()

    code, out, _ = utils_run.run_util(home, "pwd-util", [], policy=OFF)
    assert code == 0 and Path(out.strip()) == home.resolve()

    code, out, _ = utils_run.run_util(home, "pwd-util", [], policy=OFF, cwd=routine_dir)
    assert code == 0 and Path(out.strip()) == routine_dir.resolve()

DEADLINE_UTIL = '''# /// script
# dependencies = []
# ///
"""deadline-util — print the deadline the runner gave this call. usage: gu deadline-util
tags: test
net: none
fs: none
"""
import os, sys
if "--selftest" in sys.argv:
    print("selftest: ok", file=sys.stderr); sys.exit(0)
print(os.environ.get("RSCHED_UTIL_TIMEOUT_S", "(unset)"))
'''


def test_run_util_exports_the_callers_deadline(tmp_path):
    """A util waiting on something slow needs its own clock INSIDE the runner's, or both expire
    together and what it had learned is lost."""
    home = tmp_path / "utils-home"
    library.ensure_library(home)
    library.write_util_file(home, "deadline-util", DEADLINE_UTIL)
    code, out, _err = utils_run.run_util(home, "deadline-util", [], timeout=90, policy=OFF)
    assert code == 0 and out.strip() == "90"
