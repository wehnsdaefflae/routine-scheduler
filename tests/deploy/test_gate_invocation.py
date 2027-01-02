"""How the gate RUNS a pytest: one at a time behind the box-wide lock, on a clock that starts at
the first test, a browser selection in the container made for it — and a gate that is told to end
takes its children with it, or they keep the lock from every gate after."""

from __future__ import annotations

import importlib.util
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from gate_builders import (
    CHECKOUT,
    GATE_DIR,
    GATE_LOCK,
    SleepingProcess,
    _gate_evidence,  # noqa: F401 — autouse: the evidence directory is the test's own
    catch_popen,
    load_gate,
    release,
    run_main,
    stage,
)


@pytest.fixture
def gate():
    return load_gate()


# ---- the lock ------------------------------------------------------------------------------

@pytest.mark.parametrize("asked", [1500, None])
def test_the_lock_ceiling_reaches_every_stage_and_the_serial_rerun(gate, asked):
    """The re-run competes for the lock last, when another gate is likeliest to have armed. With
    no flag nothing is overridden."""
    got = release(gate, {"fast": stage("fast", exit_code=1, failed=["tests/t.py::x"]),
                         "fast-serial": stage("fast-serial"), "ui": stage("ui")},
                  first="quality", budget=gate.UI_SERIAL_FLOOR_S + 600, lock_wait=asked)
    assert {call["label"]: call["lock_wait"] for call in got.calls} == dict.fromkeys(
        ("fast", "fast-serial", "ui"), asked)


@pytest.mark.parametrize("asked", [1500, None])
def test_a_detached_child_is_handed_the_ceiling_only_when_one_was_asked(
        gate, monkeypatch, tmp_path, asked):
    sent = catch_popen(gate, monkeypatch)
    gate._spawn_detached(tmp_path, tmp_path, "stamp", "quality", "python", mode="release",
                         args=(), lock_wait=asked)
    [command] = sent
    assert ("--lock-wait" in command) == bool(asked)
    if asked:
        assert command[command.index("--lock-wait") + 1] == str(asked)


def test_a_lock_still_held_is_explained_with_the_ceiling_that_gave_up(gate, tmp_path):
    """Told "after 30s", a caller who paid for 1500 goes looking for a gate that ended long ago."""
    empty = tmp_path / "empty.log"
    empty.write_text("")
    default, raised = gate._not_a_red(1, [], empty), gate._not_a_red(1, [], empty, 1500)
    assert f"{gate._LOCK_WAIT_S}s" in default and "--lock-wait" in default
    assert "1500s" in raised


@pytest.mark.parametrize(("log", "denied"), [
    (('INTERNALERROR> File "pytest_rerunfailures.py", line 1, in __init__\n'
      'INTERNALERROR>     self.sock.bind(("127.0.0.1", 0))\n'
      "INTERNALERROR> PermissionError: [Errno 13] Permission denied\n"), True),
    ("INTERNALERROR> RuntimeError: something else entirely\n", False),
], ids=["a denied socket", "another internal error"])
def test_a_denied_rerun_socket_is_named_and_no_other_internal_error_is(gate, tmp_path, log,
                                                                       denied):
    """A child's sandbox denies the rerun plugin its status socket: exit 3 before collection, the
    exit a memory refusal gives too. The advice needs BOTH flags, because disabling the plugin
    alone trips the strict config on its own key."""
    path = tmp_path / "stage.log"
    path.write_text(log)
    said = gate._not_a_red(3, [], path)
    assert "exit 3" in said
    assert log.splitlines()[-1].removeprefix("INTERNALERROR> ") in said
    for word in ("no:rerunfailures", "PytestConfigWarning", "NOT a memory refusal"):
        assert (word in said) == denied


# ---- the clock -----------------------------------------------------------------------------

@pytest.mark.parametrize(("spare", "granted"), [
    (600, 600), (0, 0), (-1000, 0), (99_999, "ceiling"),
])
def test_what_precedes_the_first_test_is_paid_from_spare_budget_alone(gate, spare, granted):
    """Capped at the memory wait, its largest term: a session that is still not testing after
    that is a report, not a fund."""
    got = gate._prelude(gate.STAGE_CEILING_S + spare, gate.STAGE_CEILING_S)
    assert got == (gate.MEM_WAIT_CEILING_S if granted == "ceiling" else granted)


def test_a_detached_release_grants_every_stage_a_prelude_beside_its_deadline(gate):
    got = release(gate, {"fast": stage("fast"), "ui": stage("ui")},
                  budget=gate.DETACHED_DEADLINE)
    assert got.labels == ["fast", "ui"]
    assert all(call["prelude"] > 0 for call in got.calls)
    assert got.calls[0]["deadline"] == gate.STAGE_CEILING_S


def _start_row() -> str:
    return json.dumps({"event": "start", "time": time.time(), "nodeid": "tests/x.py::t"}) + "\n"


def test_the_first_start_row_is_the_clock(gate, tmp_path):
    """Not the session's own: that may sit in the lock, in collection or in the memory wait."""
    ledger = tmp_path / "p.jsonl"
    assert gate._first_test_at(ledger) is None
    session = json.dumps({"event": "session_start", "time": 1000.0}) + "\n"
    ledger.write_text(session)
    assert gate._first_test_at(ledger) is None
    ledger.write_text(session + "{half written\n"
                      + "".join(json.dumps({"event": "start", "time": at}) + "\n"
                                for at in (1234.5, 1300.0)))
    assert gate._first_test_at(ledger) == 1234.5


@pytest.mark.slow
def test_a_slow_prelude_does_not_eat_the_testing_deadline(gate, tmp_path):
    """The first test starts at 0.6 s and the stage has 1 s OF TESTING, so an exit at 1.3 s is a
    green one; on a clock from process start it would be killed at 1.0 s with no failure."""
    gate._TEST_START_POLL_S = 0.05
    ledger = tmp_path / "p.jsonl"
    threading.Timer(0.6, lambda: ledger.write_text(_start_row())).start()
    code, timed_out, began = gate._await_tests(SleepingProcess(1.3), ledger, 1, 2)
    assert (code, timed_out) == (0, False)
    assert began is not None, "the watcher never saw the first test"


def test_a_stage_that_ends_inside_one_poll_is_still_measured(gate, tmp_path):
    """`None` must mean that no test ever started, so the ledger is read once more at the end."""
    ledger = tmp_path / "p.jsonl"
    threading.Timer(0.05, lambda: ledger.write_text(_start_row())).start()
    _code, _timed_out, began = gate._await_tests(SleepingProcess(0.2), ledger, 30, 0)
    assert began is not None


@pytest.mark.slow
@pytest.mark.parametrize("testing", [False, True], ids=["before a test", "after the first test"])
def test_a_wedged_stage_is_ended_at_its_deadline(gate, monkeypatch, tmp_path, testing):
    """It would hold the box-wide lock from every other gate. Once testing has begun the prelude
    allowance, 600 s here, is spent and gone."""
    ledger, killed = tmp_path / "p.jsonl", []
    if testing:
        ledger.write_text(_start_row())
    wedged = SleepingProcess(30)
    monkeypatch.setattr(gate.os, "killpg", lambda pid, sig: (killed.append(sig), wedged.die()))
    code, timed_out, began = gate._await_tests(wedged, ledger, 1, 600 if testing else 0)
    assert (code, timed_out, began is not None) == (124, True, testing)
    assert killed[0] == signal.SIGTERM


def test_a_selection_is_keyed_by_what_it_runs_so_its_cost_can_be_read_from_history(gate):
    whole = gate.selection_key(["--durations=15"])
    assert (whole["selection"], whole["selection_workers"]) == ("whole-suite", "auto")
    two = gate.selection_key(["-n", "0", "tests/test_a.py", "tests/test_b.py"])
    assert two["selection"] != whole["selection"]
    assert two["selection_workers"] == "0", "the same paths at four workers hold gigabytes more"
    assert len(two["selection"]) <= 16, "a key, never the path list itself"
    assert two["selection"] == gate.selection_key(
        ["tests/test_b.py", "tests/test_a.py"])["selection"], "order splits no history"
    assert gate.selection_key(["-m", "ui"])["selection_marks"] == "ui"


# ---- the stage's temp root -----------------------------------------------------------------

def test_a_stage_runs_under_the_gates_own_temp_root_and_never_the_callers(gate, monkeypatch,
                                                                          tmp_path):
    """A gate armed from inside a routine run inherits that run's scratch TMPDIR — 41 bytes deep
    inside the live routines home — and the suite builds unix sockets under it, so tests the
    candidate never touched red on `AF_UNIX path too long`. The gate judges the candidate, so it
    brings its own temp root (F1121)."""
    mine = tmp_path / "gate-tmp"
    monkeypatch.setattr(gate, "_temp_root", lambda: mine)
    for var in ("TMPDIR", "TEMP", "TMP"):
        monkeypatch.setenv(var, "/home/mark/routines/.scratch/0e7ddc84134b")
    env = gate._env(tmp_path)
    assert [env[var] for var in ("TMPDIR", "TEMP", "TMP")] == [str(mine)] * 3


def test_the_temp_root_is_short_enough_for_a_unix_socket(gate):
    """108 bytes is the whole socket path, and pytest's per-test directory plus the socket name
    take most of it, so the root's bound is the MEASURED edge and not a margin below 108: 24
    characters passed all 103 guest-machine tests on 2027-01-02 and 25 failed 11 of them."""
    # The measured edge, not a margin below 108: a bound of 48 is what 2.37.0 shipped, and the
    # first release gate run under it chose a 43-character root and red 62 tests.
    assert gate.TEMP_ROOT_MAX <= 24
    assert all(len(str(gate._under_real_home(c))) <= gate.TEMP_ROOT_MAX
               for c in gate.TEMP_ROOT_CANDIDATES)


def test_a_relocated_home_cannot_lengthen_the_temp_root(gate, monkeypatch):
    """`~` reads `$HOME`, and a relocated home is by construction longer than the real one —
    `_home_beside` relocates this gate's own. Measured: armed under `HOME=~/.cache/th` the
    fallback expanded to 43 characters and the release gate red 62 tests, 59 on AF_UNIX."""
    real = gate._under_real_home("~/x")
    monkeypatch.setenv("HOME", str(Path(real.parent) / "deep" / "deeper" / "deepest"))
    assert gate._under_real_home("~/x") == real
    assert gate._under_real_home("/var/plain") == Path("/var/plain")   # no `~`: returned as given


def test_the_first_writable_short_candidate_is_the_one_chosen(gate, tmp_path):
    """`/tmp` is the normal answer; a sandbox that closed it — every routine run since 2.28.0 —
    falls through to the next candidate rather than back to the caller's TMPDIR."""
    closed, open_ = tmp_path / "closed", tmp_path / "open"
    closed.mkdir(mode=0o500)
    roomy = len(str(tmp_path)) + 16
    try:
        assert gate._temp_root((str(closed), str(open_)), roomy) == open_
    finally:
        closed.chmod(0o700)


def test_a_candidate_longer_than_the_bound_is_not_chosen(gate, tmp_path):
    """A writable root is no use if the sockets under it cannot be bound."""
    short = tmp_path / "s"
    deep = tmp_path / ("d" * 16)
    roomy = len(str(short))
    assert gate._temp_root((str(deep), str(short)), roomy) == short
    assert gate._temp_root((str(deep),), roomy) is None


def test_a_gate_that_can_make_no_temp_root_says_so_rather_than_failing_silently(gate, monkeypatch,
                                                                               capsys, tmp_path):
    """Falling back to the caller's TMPDIR is the one state in which a red may be about the
    caller, so it is never silent."""
    monkeypatch.setattr(gate, "_temp_root", lambda: None)
    monkeypatch.setenv("TMPDIR", "/home/mark/routines/.scratch/0e7ddc84134b")
    env = gate._env(tmp_path)
    assert env["TMPDIR"] == "/home/mark/routines/.scratch/0e7ddc84134b"
    assert "no temp root of my own" in capsys.readouterr().err


def test_a_temp_root_inside_the_home_brings_a_home_of_its_own(gate, monkeypatch, tmp_path):
    """On a box whose sandbox closed `/tmp`, the gate's own root has to go under `~` — and three
    tests read `$HOME` to decide (a bare ServerConfig names no path under the home; Landlock
    refuses a write under a home the run holds no root over). MEASURED 2027-01-02 on the
    UNTOUCHED served checkout: they red under `TMPDIR=~/.cache/gatetmp` and pass with a HOME
    beside it, so the relocation is the gate's, not the candidate's."""
    home = tmp_path / "home"
    inside = home / ".cache" / "rsched-gate-tmp"
    inside.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(gate, "_temp_root", lambda: inside)
    env = gate._env(tmp_path)
    assert env["TMPDIR"] == str(inside)
    assert Path(env["HOME"]).is_dir()
    # The hermetic assertion is a SUBSTRING test over the paths the suite builds under TMPDIR,
    # so a home beside the temp tree passes where the real one — and any home above it — fails.
    under_tmpdir = str(inside / "pytest-of-someone" / "pytest-0" / "hermetic-home" / "routines")
    assert env["HOME"] not in under_tmpdir
    assert str(home) in under_tmpdir


def test_a_temp_root_outside_the_home_leaves_the_home_alone(gate, monkeypatch, tmp_path):
    """`/tmp` is the normal answer, and there the real home is what every stage should see: a
    relocation nobody needs would hide the operator's own caches from the suite."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(gate, "_temp_root", lambda: tmp_path / "elsewhere")
    assert gate._home_beside(tmp_path / "elsewhere") is None
    assert gate._env(tmp_path)["HOME"] == str(home)


def test_the_uitest_container_is_not_handed_a_temp_root_of_this_host():
    """The browser stage runs in its own container, which has its own `/tmp` and cannot see a
    path chosen here — so the carried environment must not take one along."""
    spec = importlib.util.spec_from_file_location(
        "uitest_protocol_under_test", CHECKOUT / "deploy" / "uitest" / "protocol.py")
    protocol = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(protocol)
    carried = protocol.carried_env({"TMPDIR": "/gate/tmp", "TEMP": "/gate/tmp",
                                    "TMP": "/gate/tmp", "PYTHONPATH": "/src"})
    assert carried == {"PYTHONPATH": "/src"}


# ---- the browser's container ---------------------------------------------------------------

@pytest.mark.parametrize(("env", "selection", "container"), [
    ({}, ["-m", "ui", "--durations=15"], True),
    ({}, ["-m", ""], True),
    ({}, ["-n", "0", "-m", "ui", "tests/ui/x.py::t"], True),
    ({}, ["--durations=15"], False),
    ({"RSCHED_TEST_CDP": "http://172.30.7.10:9222"}, ["-m", "ui"], False),
], ids=["the ui stage", "everything", "the serial re-run", "the fast stage", "attached mode"])
def test_a_browser_selection_runs_in_the_uitest_container(gate, env, selection, container):
    """In the engine container a browser suite shares the daemon's memory cgroup, and the kernel
    takes the daemon."""
    prefix = gate._uitest(env, selection)
    assert bool(prefix) == container
    if container:
        assert prefix[:2] == [sys.executable, gate.UITEST_SUBMIT]
        assert prefix[-1] == "--"
        assert str(gate.GATE_PROGRESS) in prefix, "the progress plugin travels with the job"
        assert gate.GATE_PROGRESS.is_file() and Path(gate.UITEST_SUBMIT).is_file()


def test_the_lock_is_taken_here_around_the_container_job(gate, monkeypatch, tmp_path):
    sent = catch_popen(gate, monkeypatch)
    for label, selection in (("ui", ["-m", "ui"]), ("fast", [])):
        gate._pytest(CHECKOUT, {}, tmp_path, "s", label, 60, selection, "PY")
    browser, fast = sent
    assert browser[:4] == fast[:4] == ["flock", "-w", str(gate._LOCK_WAIT_S), GATE_LOCK]
    assert browser.index(gate.UITEST_SUBMIT) < browser.index("PY")
    assert gate.UITEST_SUBMIT not in fast


#: A `playwright` that starts nothing, and a browser builder that records where it was found.
STUB_PLAYWRIGHT = """
class _Anything:
    def __call__(self, *a, **k): return self
    def __getattr__(self, name): return self
sync_playwright = _Anything()
"""
STUB_BUILDER = """
class _Page:
    def set_content(self, html): pass
    def title(self): return "Gate preflight"
class _Browser:
    def new_context(self): return self
    def new_page(self): return _Page()
    def close(self): pass
def acquire(playwright, who):
    print("builder:", __file__)
    return _Browser()
"""


def test_the_browser_preflight_launches_through_the_suites_own_builder(gate, tmp_path):
    """The browser comes from the builder the candidate's tree keeps in its support folder."""
    tree = tmp_path / "tree"
    home = tree / "tests" / "support"
    home.mkdir(parents=True)
    (home / "browsersource.py").write_text(STUB_BUILDER)
    (tree / "playwright").mkdir()
    (tree / "playwright" / "__init__.py").write_text("")
    (tree / "playwright" / "sync_api.py").write_text(STUB_PLAYWRIGHT)
    gate._uitest = lambda env, extra: []
    code, text = gate._launch_preflight(tree, dict(os.environ), tmp_path, "1", sys.executable)
    assert code == 0, (tmp_path / "1.preflight.log").read_text()
    found = text.split("builder: ")[1].splitlines()[0]
    assert (tree / found).resolve() == (home / "browsersource.py").resolve()


# ---- a gate that is told to end --------------------------------------------------------------

def _children(pid: int) -> list[int]:
    """Every live descendant of `pid`, from /proc."""
    kids: dict[int, list[int]] = {}
    for entry in Path("/proc").iterdir():
        try:
            parent = int((entry / "stat").read_text().rsplit(")", 1)[1].split()[1])
            kids.setdefault(parent, []).append(int(entry.name))
        except (OSError, IndexError, ValueError):
            continue
    found, stack = [], [pid]
    while stack:
        found += (new := kids.get(stack.pop(), []))
        stack += new
    return found


def _lock_is_free() -> bool:
    return subprocess.run(["flock", "-n", GATE_LOCK, "true"], capture_output=True,
                          check=False).returncode == 0


def _until(true, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while not (held := true()) and time.monotonic() < deadline:
        time.sleep(0.1)
    return bool(held)


@pytest.mark.slow
def test_a_terminated_gate_takes_its_pytest_children_with_it():
    """A REAL gate, because the defect is a process surviving a signal, which a mock cannot be
    wrong about, and because the reaper re-raises the signal to keep the exit status honest."""
    free_before = _lock_is_free()       # another gate on this box holds it as an orphan would
    gate = subprocess.Popen(
        [sys.executable, str(GATE_DIR / "candidate_gate.py"), str(CHECKOUT), "tests",
         "--python", sys.executable, "tests/engine/assists/test_assists.py", "-x"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    # flock and the pytest it runs; behind another gate's lock, flock alone, which is the child
    # an orphan would leave holding the queue
    _until(lambda: len(_children(gate.pid)) >= 2 or gate.poll() is not None, 10)
    spawned = _children(gate.pid)
    gate.terminate()
    try:
        gate.wait(timeout=20)
        alive = lambda: [pid for pid in spawned if Path(f"/proc/{pid}").exists()]  # noqa: E731
        assert spawned, "no child was ever seen, so this proves nothing"
        assert _until(lambda: not alive(), 6), f"left running: {alive()}"
        assert not free_before or _lock_is_free(), "an orphan still holds the gate lock"
    finally:
        gate.kill()
        gate.wait(timeout=10)
        for pid in spawned:
            try:
                os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                continue


def test_a_pid_that_is_already_gone_neither_raises_nor_stays_registered(gate):
    """A stage that finished and discarded its pid races a signal arriving just after."""
    gate._LIVE_GROUPS.add(999_999)
    gate._kill_live_groups()
    assert not gate._LIVE_GROUPS


def test_only_a_mode_that_can_own_children_installs_the_reaper(gate):
    before = signal.getsignal(signal.SIGTERM)
    run_main(gate, str(CHECKOUT), "status", "--stamp", "no-such-stamp")
    assert signal.getsignal(signal.SIGTERM) is before
    gate._spawn_detached = lambda *a, **k: "STAMP"
    run_main(gate, str(CHECKOUT), "tests", "--detach", "-q")
    assert signal.getsignal(signal.SIGTERM) is gate._reap_live_groups
