"""The seeded `pytest-run` util (`util-seed/utils/pytest-run`): the verdict a routine gates on,
what it is shown of a red suite, and the deadline that ends a suite before the scheduler ends the
util. The suites are stand-ins; only the import check starts `uv`.
"""

from __future__ import annotations

import json
import shlex
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from helpers import needs_uv
from rsched.core import procgroup
from seed_utils import load_seed_util

RED = """collected 757 items
=================================== FAILURES ===================================
_____________________________ test_ledger_roundtrip ____________________________
E       AssertionError: assert 3 == 4
=========================== short test summary info ============================
FAILED test_ledger.py::test_ledger_roundtrip - AssertionError: assert 3 == 4
================= 1 failed, 756 passed in 21.09s =================
"""


@pytest.fixture
def util():
    return load_seed_util("pytest-run")


@pytest.fixture
def call(util, monkeypatch, capsys):
    """`gu pytest-run …` in-process: (exit code, stdout, stderr)."""
    def _call(*argv: object):
        monkeypatch.setattr(sys, "argv", ["main.py", *map(str, argv)])
        try:
            code = util.main()
        except SystemExit as exc:          # argparse's own exit
            code = exc.code
        return code, *capsys.readouterr()
    return _call


@pytest.fixture
def default_suite(util, monkeypatch):
    """Answer the default command from a list of (exit code, stdout, stderr), recording each
    (argv, timeout) it was run with."""
    runs: list = []

    def answer(*answers):
        left = iter(answers)

        def fake(argv, cwd, timeout):
            runs.append((list(argv), timeout))
            return next(left)
        monkeypatch.setattr(util, "run_suite", fake)
        return runs
    return answer


def _python(code: str) -> str:
    return shlex.join([sys.executable, "-c", code])


# ---- the verdict --------------------------------------------------------------------------------


def test_a_green_suite(call, default_suite, tmp_path):
    runs = default_suite((0, "=== 119 passed, 3 skipped in 6.44s ===\n", ""))
    code, out, err = call(tmp_path)
    assert (code, out, err) == (0, "PASS (exit 0) — 119 passed, 3 skipped in 6.44s\n", "")
    assert runs[0][0] == ["uv", "run", "--project", str(tmp_path), "pytest", "-q"]


def test_a_red_suite_exits_1_and_shows_why(call, default_suite, tmp_path):
    """Never 2, which the scheduler counts as the caller's own usage error."""
    default_suite((1, RED, "a warning\n"), (1, RED, "a warning\n"))
    code, out, err = call(tmp_path)
    assert (code, out) == (1, "FAIL (exit 1) — 1 failed, 756 passed in 21.09s\n")
    assert err.startswith("=================================== FAILURES")
    assert "assert 3 == 4" in err and err.endswith("--- stderr ---\na warning\n")
    result = json.loads(call(tmp_path, "--json")[1])
    assert (result["ok"], result["exit"], result["repo"]) == (False, 1, str(tmp_path))
    assert result["has_test_summary"] and result["stderr_tail"] == "a warning"
    assert "collected 757 items" not in result["failure_section"]


def test_a_red_run_without_failure_detail_shows_its_tail(call, tmp_path):
    code, out, err = call(tmp_path, "--cmd", _python("print('no such thing'); exit(3)"))
    assert (code, out) == (1, "FAIL (exit 3) — no such thing\n")
    assert err == "no such thing\n"


@pytest.mark.parametrize(("out", "err", "starts"), [
    (RED[RED.index("=========================== short"):], "", "=========================== short"),
    ("", "=== ERRORS ===\nReferenceError: foo\n", "=== ERRORS ==="),
    ("119 passed in 6.44s", "", ""),
], ids=["recap only", "on stderr", "none"])
def test_the_failure_section_is_found_wherever_it_is(util, out, err, starts):
    section = util.extract_failure_section(out, err)
    assert section.startswith(starts) and bool(section) == bool(starts)


def test_a_runaway_failure_section_keeps_both_ends(util):
    section = util.extract_failure_section(
        "=== FAILURES ===\n" + "X" * 40000 + "\nE   AssertionError: tail-marker\n", "")
    assert len(section) < util.FAILURE_SECTION_CAP + 100
    assert "FAILURES" in section and "elided" in section and "tail-marker" in section


# ---- a custom command ---------------------------------------------------------------------------


@pytest.mark.parametrize(("printed", "line"), [
    ("58 passed (58)\\ngrep output", "PASS (exit 0) — grep output"),
    ("setup\\n2 passed in 1s", "PASS (exit 0) — 2 passed in 1s"),
    ("inner failed with 23\\ndone",
     "NO TEST VERDICT (exit 0, no test-summary line found) (exit 0) — done"),
])
def test_a_custom_command_is_summed_up_by_what_it_ended_with(call, tmp_path, printed, line):
    """An earlier step's summary is not the verdict on the last one, and a command that exited 0
    with no summary at all has not shown that a test ran."""
    assert call(tmp_path, "--cmd", _python(f"print('{printed}')")) == (0, line + "\n", "")


def test_a_custom_command_keeps_its_quoted_inner_command(util):
    assert util.split_cmd("bash -c 'pytest -q > out.txt 2>&1; cat out.txt'") == [
        "bash", "-c", "pytest -q > out.txt 2>&1; cat out.txt"]
    assert util.split_cmd('pytest -k "a && b" x\\;y') == ["pytest", "-k", "a && b", "x;y"]


@pytest.mark.parametrize(("cmd", "why"), [
    ("bash -c 'pytest -q", "not a valid command line"), ("   ", "is empty"),
    ('cat > f.sh <<"SH"\nset -x\nSH', "SINGLE LINE"),
    ("a; b", "(';')"), ("a && b", "('&&')"), ("a || b", "('||')"), ("a | b", "('|')"),
    ("a > b", "('>')"), ("a < b", "('<')"), ("bash -c 'x' > out", "('>')"),
])
def test_a_command_only_a_shell_could_run_is_refused_by_name(call, tmp_path, cmd, why):
    code, out, err = call(tmp_path, "--cmd", cmd)
    assert (code, out) == (1, "") and err.startswith("error: --cmd") and why in err


# ---- the deadline -------------------------------------------------------------------------------


@pytest.mark.parametrize(("budget", "timeout"), [
    ("300", 255), ("20", 10), ("", 600), ("soon", 600), ("0", 600)])
def test_the_suites_deadline_sits_inside_the_calls(util, monkeypatch, budget, timeout):
    monkeypatch.setenv("RSCHED_UTIL_TIMEOUT_S", budget)
    assert util.default_timeout() == timeout
    assert util.TERM_GRACE_S == procgroup.TERM_GRACE_S


@pytest.mark.slow     # waits for a suite's own deadline
def test_an_overrunning_suite_is_ended_whole_and_reported(call, tmp_path):
    pidfile = tmp_path / "child.pid"
    suite = ("import subprocess, time; print('collected 3 items', flush=True); "
             "p = subprocess.Popen(['sleep', '60']); "
             f"open({str(pidfile)!r}, 'w').write(str(p.pid)); time.sleep(60)")
    started = time.monotonic()
    code, out, _ = call(tmp_path, "--timeout", 3, "--json", "--cmd", _python(suite))
    assert time.monotonic() - started < 30
    result = json.loads(out)
    assert (code, result["ok"], result["exit"], result["timed_out"]) == (1, False, -1, True)
    assert result["tail"] == "collected 3 items"
    stat = Path(f"/proc/{pidfile.read_text()}/stat")
    assert not stat.exists() or stat.read_text().rsplit(")", 1)[1].split()[0] == "Z"


# ---- the environment ----------------------------------------------------------------------------

SYNC_FAILURE = "error: failed to remove file `/opt/venv/bin/x`: Permission denied (os error 13)"


def test_an_environment_uv_cannot_sync_is_used_as_provisioned(call, default_suite, tmp_path):
    runs = default_suite((2, "", SYNC_FAILURE), (0, "2 passed in 1s", ""))
    code, out, _ = call(tmp_path)
    assert (code, out) == (0, "PASS (exit 0) (retried --no-sync) — 2 passed in 1s\n")
    assert runs[1][0] == ["uv", "run", "--no-sync", "--project", str(tmp_path), "pytest", "-q"]


@pytest.mark.parametrize(("out", "err"), [
    ("2 failed, 3 passed in 1s", SYNC_FAILURE), ("", "warning: VIRTUAL_ENV ignored")])
def test_a_suite_that_ran_is_never_run_again(call, default_suite, tmp_path, out, err):
    runs = default_suite((1, out, err))
    assert call(tmp_path)[0] == 1
    assert len(runs) == 1


# ---- which tree the suite would test --------------------------------------------------------------


@needs_uv
def test_a_package_loaded_from_another_tree_stops_the_gate(call, tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "probe-pkg"\nversion = "0"\nrequires-python = ">=3.10"\n')
    (tmp_path / "probepkg").mkdir()
    (tmp_path / "probepkg" / "__init__.py").touch()
    ran = _python("print('the suite ran')")
    code, out, _ = call(tmp_path, "--cmd", ran, "--json",
                        "--verify-import", f"probepkg={tmp_path}/elsewhere/../")
    assert code == 0
    assert json.loads(out)["import_checks"] == [{
        "name": "probepkg", "expected_under": f"{tmp_path}/elsewhere/../", "ok": True,
        "loaded": str(tmp_path / "probepkg" / "__init__.py")}]
    code, out, _ = call(tmp_path, "--cmd", ran, "--verify-import", f"probepkg={tmp_path}/src",
                        "--verify-import", f"nosuchpkg={tmp_path}")
    assert code == 1
    assert out.startswith("FAIL (exit -1) — wrong source loaded, suite not run: probepkg: loaded")
    assert "nosuchpkg: import failed — " in out and "the suite ran" not in out


def test_the_import_check_is_spent_from_the_suites_own_deadline(call, util, default_suite,
                                                                monkeypatch, tmp_path):
    """Else the two together outlast the call, and the scheduler ends the util with nothing told."""
    now = [0.0]

    def probe(*_args, **_kwargs):
        now[0] += 40
        return SimpleNamespace(returncode=0, stdout=f"{tmp_path}/pkg.py\n", stderr="")
    monkeypatch.setattr(util, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(util.subprocess, "run", probe)
    runs = default_suite((0, "1 passed in 1s", ""))
    assert call(tmp_path, "--timeout", 100, "--verify-import", f"pkg={tmp_path}")[0] == 0
    assert runs[0][1] == 60


# ---- a bad call ---------------------------------------------------------------------------------


@pytest.mark.parametrize(("argv", "why"), [
    (["--cmd", "pytest -q"], "REPO_PATH is required"),
    ([".", "--verify-import", "no-equals"], "must be NAME=PATH"),
    ([".", "--verify-import", "=/tree"], "both non-empty"),
])
def test_a_bad_call_exits_2_and_shows_the_documented_usage(call, util, argv, why):
    code, out, err = call(*argv)
    assert (code, out) == (2, "")
    assert why in err and util.USAGE in err
    assert "[repo_path]" not in err and util.USAGE in util.__doc__


def test_a_path_that_is_no_directory_exits_1(call, tmp_path):
    assert call(tmp_path / "gone") == (1, "", f"error: {tmp_path / 'gone'} is not a directory\n")
