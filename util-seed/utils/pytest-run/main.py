# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""pytest-run — run a Python project's test suite and report pass/fail (routines have no shell).

usage: gu pytest-run REPO_PATH [--cmd "uv run pytest -q"] [--timeout SECS] [--verify-import NAME=PATH ...] [--json]
calls: (none)
tags: dev, testing, code
net: outbound
fs: roots

Runs the test suite in REPO_PATH and returns a structured verdict: ok (exit 0), the summary
line, the tail of both output streams, and on a red run the failure section. Meant as the gate a
routine checks before it commits an edit to a project's own tree. The default command is
`uv run --project REPO_PATH pytest -q`.

--cmd replaces it, run IN the repo without a shell: one line, and any `;`, `&&`, `||`, `|`, `>`
or `<` inside a quoted `bash -c '…'`. `ok` is then only that command's exit code, and
`has_test_summary` says whether its output held a test summary at all.

--verify-import NAME=PATH (repeatable) first proves that `import NAME` in the project's
environment loads from under PATH. A package that imports proves nothing about WHICH tree it
came from: an editable install of another checkout resolves as cleanly as the one under test. On
a mismatch or an import error the suite is NOT run and the verdict is FAIL. `import_checks`
names what loaded and what was expected, on a green run too.
  gu pytest-run /worktree --verify-import rsched=/worktree/src --json

exit codes: 0 = green suite, 1 = red suite or a call that could not run, 2 = bad arguments. A red
suite is never 2, which the scheduler counts as the caller's own usage error.

--timeout DEFAULTS from the deadline this call was given (RSCHED_UTIL_TIMEOUT_S, less the grace
and a margin; 600 when run by hand), so a suite that overruns is ended HERE and the result says
so (`timed_out: true`, exit -1) with everything the suite printed up to then. Ending it means its
whole process group: SIGTERM, then SIGKILL 30 s later for what ignores that.

If the default `uv run` fails while PREPARING the environment rather than running tests (an
environment the caller mounts read-only, say) it is retried ONCE with `uv run --no-sync`, which
uses the environment as provisioned.

--selftest runs offline, on output samples and a stand-in suite; it does not spawn pytest."""

import argparse
import contextlib
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import FrameType

#: Printed on every refusal: the docstring's own usage line, so the two cannot drift.
USAGE = next(line for line in __doc__.splitlines() if line.startswith("usage:"))

#: The suite's deadline when nothing exported the caller's own (a call made by hand).
DEFAULT_TIMEOUT_S = 600
#: Between SIGTERM and SIGKILL for a suite being ended: the scheduler's own grace
#: (`rsched.core.procgroup.TERM_GRACE_S`), which a test that runs git needs to delete its
#: index.lock.
TERM_GRACE_S = 30
#: What is left of the call's deadline once the suite's has passed and the grace is spent: room
#: to read the capture and print the verdict before the scheduler ends this util.
REPORT_MARGIN_S = 15
#: The least a suite is given, however small the call's own deadline.
MIN_TIMEOUT_S = 10
#: One import probe's deadline. It has to cover uv preparing the environment.
PROBE_TIMEOUT_S = 60
#: Characters of failure detail; a runaway traceback must not flood the caller's observation.
FAILURE_SECTION_CAP = 12000
TAIL_LINES = 30


def default_timeout() -> int:
    """The scheduler's deadline for this call, less the grace an ended suite gets and a margin
    to report in, so that the suite's own deadline always passes first."""
    try:
        budget = int(os.environ.get("RSCHED_UTIL_TIMEOUT_S", ""))
    except ValueError:
        return DEFAULT_TIMEOUT_S
    if budget <= 0:
        return DEFAULT_TIMEOUT_S
    return max(budget - TERM_GRACE_S - REPORT_MARGIN_S, MIN_TIMEOUT_S)


# --------------------------------------------------------------------- reading the output ---

_SUMMARY_RE = re.compile(r"\d+\s+(?:passed|failed|errors?|skipped|xfailed|deselected)")
#: Where pytest's failure detail starts ("==== FAILURES ===="), and its trailing recap.
_FAILURES_RE = re.compile(r"=+\s*(?:FAILURES|ERRORS)\s*=+")
_RECAP_RE = re.compile(r"=+\s*short test summary info\s*=+")
#: What uv says when it could not build or sync the environment.
_UV_ENV_FAILURES = ("failed to remove", "failed to sync", "failed to prepare",
                    "failed to install", "permission denied", "read-only file system")


def parse_summary(out: str, err: str, exit_code: int, *, custom: bool = False) -> dict:
    """The verdict of a command that ended. `ok` is its exit code and nothing else; the summary
    is what a reader is shown.

    The project's own suite is summed up by its last summary-shaped line. A custom command is
    summed up by its LAST line, whatever that is: a summary earlier in its output describes a
    step that is not the one that just ran.
    """
    lines = [ln.strip(" =") for ln in f"{out}\n{err}".splitlines() if ln.strip()]
    summaries = [ln for ln in lines if _SUMMARY_RE.search(ln)]
    last = lines[-1] if lines else ""
    return {"ok": exit_code == 0, "exit": exit_code,
            "summary": summaries[-1] if summaries and not custom else last,
            "has_test_summary": bool(summaries)}


def extract_failure_section(out: str, err: str, cap: int = FAILURE_SECTION_CAP) -> str:
    """Pytest's failure detail through the end of the output, or its recap alone when there is
    no detail (`--tb=no`), or "". Truncated in the MIDDLE, because a traceback's first frames
    and its final assertion both matter."""
    lines = f"{out}\n{err}".splitlines()
    starts = (i for heading in (_FAILURES_RE, _RECAP_RE)
              for i, line in enumerate(lines) if heading.fullmatch(line.strip()))
    start = next(starts, None)
    if start is None:
        return ""
    section = "\n".join(lines[start:]).strip()
    if len(section) <= cap:
        return section
    half = cap // 2
    return (f"{section[:half]}\n\n... [{len(section) - 2 * half} chars of failure output "
            f"elided] ...\n\n{section[-half:]}")


def looks_like_uv_env_failure(out: str, err: str) -> bool:
    """Whether uv failed to PREPARE the environment, so pytest never ran. A red suite always
    prints a summary line, which tells the two apart."""
    text = f"{out}\n{err}".lower()
    return (not _SUMMARY_RE.search(text) and "error:" in text
            and any(marker in text for marker in _UV_ENV_FAILURES))


# --------------------------------------------------------------------------- the command ---

def _unquoted_operator(cmd: str) -> str | None:
    """The first shell operator OUTSIDE any quoting, or None. Quote state is tracked, because
    the same characters inside `bash -c '…'` are that shell's to read."""
    quote = ""
    i = 0
    while i < len(cmd):
        c = cmd[i]
        if c == "\\" and quote != "'":
            i += 2
            continue
        if quote:
            quote = "" if c == quote else quote
        elif c in "'\"":
            quote = c
        elif cmd[i:i + 2] in ("&&", "||"):
            return cmd[i:i + 2]
        elif c in ";|><":
            return c
        i += 1
    return None


def split_cmd(cmd: str) -> list[str]:
    """--cmd as argv, split the way a shell would, so a quoted inner command stays whole.

    There is no shell behind it. A second line or a bare operator would reach the first program
    as literal arguments and fail with an error that names the wrong cause, so both are refused
    by name, as is an unbalanced quote. Raises ValueError.
    """
    if "\n" in cmd:
        raise ValueError(
            "--cmd must be a SINGLE LINE — it is passed to shlex.split(), which has no shell "
            "behind it to interpret a multi-line script (newlines are just whitespace to it, "
            "silently collapsing a heredoc into one line and misdirecting the first token of "
            "every later line at the wrong program). Write the script to a file with write_file "
            "and run it instead, e.g. --cmd \"bash /abs/path/to/script.sh\"")
    operator = _unquoted_operator(cmd)
    if operator:
        raise ValueError(
            f"--cmd contains an UNQUOTED shell operator ({operator!r}) — shlex.split() has no "
            "shell behind it to interpret ';', '&&', '||', '|', '>' or '<': the whole string "
            "becomes ordinary argv tokens, so the operator character is handed to the first "
            "program as literal text (often producing an unrelated exit 127 'No such file or "
            "directory' that looks like a missing script, not like this cause). Wrap it so a "
            "REAL shell interprets it: --cmd \"bash -c 'cmd1; cmd2'\"")
    try:
        argv = shlex.split(cmd)
    except ValueError as exc:
        raise ValueError(f"--cmd is not a valid command line ({exc}): {cmd!r}. "
                         "Quote inner commands normally, e.g. --cmd \"bash -c 'pytest -q'\""
                         ) from exc
    if not argv:
        raise ValueError("--cmd is empty")
    return argv


def _end_group(proc: "subprocess.Popen[bytes]") -> None:
    """End the process group `proc` leads the way `rsched.core.procgroup.terminate` does:
    SIGTERM to every member, up to TERM_GRACE_S for ALL of them to exit, SIGKILL for whatever is
    left. The leader is reaped either way."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGTERM)
    deadline = time.monotonic() + TERM_GRACE_S
    while True:
        proc.poll()                    # reap the leader first: its zombie answers for the group
        try:
            os.killpg(proc.pid, 0)
        except ProcessLookupError:
            return
        if time.monotonic() >= deadline:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            return
        time.sleep(0.05)


def run_suite(argv: list[str], cwd: Path, timeout: float) -> tuple[int | None, str, str]:
    """Run the test command: (its exit code, or None when it was ended at `timeout`; stdout;
    stderr), with everything it printed either way.

    The command leads a process group of its own, because ending it has to reach the suite:
    `uv run` starts pytest as its CHILD, and a suite starts servers and browsers. The capture
    goes to files rather than pipes, so a member that survives holding one cannot stall the
    read. A SIGTERM to this util reaches only the util's OWN group; it is passed on, the suite
    ends, and the verdict reports what it printed before it did.
    """
    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as out_f, \
            tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as err_f:
        proc = subprocess.Popen(argv, cwd=str(cwd), stdin=subprocess.DEVNULL, stdout=out_f,
                                stderr=err_f, start_new_session=True)

        def pass_on(signum: int, _frame: FrameType | None) -> None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signum)

        previous = signal.signal(signal.SIGTERM, pass_on)
        code: int | None = None
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            _end_group(proc)
        except BaseException:
            _end_group(proc)
            raise
        finally:
            signal.signal(signal.SIGTERM, previous)
        out_f.seek(0)
        err_f.seek(0)
        return code, out_f.read(), err_f.read()


# ------------------------------------------------------------------------ which tree loads ---

def parse_import_spec(spec: str) -> tuple[str, str]:
    """`NAME=PATH` as (name, path), split on the first `=`. Raises ValueError."""
    name, sep, path = spec.partition("=")
    name, path = name.strip(), path.strip()
    if not sep:
        raise ValueError(f"--verify-import {spec!r} must be NAME=PATH "
                         "(e.g. --verify-import rsched=/worktree/src)")
    if not name or not path:
        raise ValueError(f"--verify-import {spec!r} must be NAME=PATH, both non-empty")
    return name, path


def verify_import(repo: Path, spec: str, timeout: float) -> dict:
    """Where `import NAME` loads from in the environment the default suite runs in:
    {name, expected_under, ok}, with `loaded`, or `error` when it did not import."""
    name, expected = parse_import_spec(spec)
    check: dict = {"name": name, "expected_under": expected, "ok": False}
    try:
        probe = subprocess.run(["uv", "run", "--project", str(repo), "python", "-c",
                                f"import {name}; print({name}.__file__)"], cwd=str(repo),
                               capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return {**check, "error": "import probe timed out"}
    if probe.returncode != 0:
        said = probe.stderr or probe.stdout or "import failed"
        return {**check, "error": said.strip()[:500]}
    printed = probe.stdout.strip().splitlines()
    loaded = Path(printed[-1] if printed else "").resolve()
    return {**check, "ok": loaded.is_relative_to(Path(expected).resolve()),
            "loaded": str(loaded)}


def _import_problem(check: dict) -> str:
    if "error" in check:
        return f"{check['name']}: import failed — {check['error']}"
    return (f"{check['name']}: loaded from {check['loaded']!r}, "
            f"expected under {check['expected_under']!r}")


# --------------------------------------------------------------------------------- the run ---

def run(repo_path: str, cmd: str = "", timeout: float = DEFAULT_TIMEOUT_S,
        verify: list[str] | None = None) -> dict:
    """The whole call as its result dict. One deadline covers the import probes, the suite and
    its retry. Raises ValueError for a call that cannot be made."""
    repo = Path(repo_path).expanduser()
    if not repo.is_dir():
        raise ValueError(f"{repo} is not a directory")
    argv = split_cmd(cmd) if cmd else ["uv", "run", "--project", str(repo), "pytest", "-q"]
    deadline = time.monotonic() + timeout

    def left(most: float = float("inf")) -> float:
        return max(min(deadline - time.monotonic(), most), 0)

    reported: dict = {}
    if verify:
        checks = [verify_import(repo, spec, max(left(PROBE_TIMEOUT_S), MIN_TIMEOUT_S))
                  for spec in verify]
        reported["import_checks"] = checks
        problems = [_import_problem(check) for check in checks if not check["ok"]]
        if problems:
            return {"ok": False, "exit": -1,
                    "summary": "wrong source loaded, suite not run: " + "; ".join(problems),
                    "tail": "", "stderr_tail": "", "repo": str(repo), **reported}

    code, out, err = run_suite(argv, repo, left())
    if not cmd and code and looks_like_uv_env_failure(out, err) and left():
        argv.insert(2, "--no-sync")
        code, out, err = run_suite(argv, repo, left())
        reported["retried_no_sync"] = True

    if code is None:
        result = {"ok": False, "exit": -1, "timed_out": True,
                  "summary": f"timed out after {timeout:g}s — the suite was ended before it "
                             "finished; what it printed until then is below"}
    else:
        result = parse_summary(out, err, code, custom=bool(cmd))
    result["tail"] = "\n".join(out.splitlines()[-TAIL_LINES:])
    result["stderr_tail"] = "\n".join(err.splitlines()[-TAIL_LINES:])
    if not result["ok"]:
        result["failure_section"] = extract_failure_section(out, err)
    return {**result, "repo": str(repo), **reported}


# ---------------------------------------------------------------------------- command line ---

def verdict_line(result: dict, *, custom: bool) -> str:
    """The one line on stdout. A custom command that exited 0 without printing any test summary
    is not called a PASS, since no test is known to have run."""
    if result.get("timed_out"):
        verdict = "TIMEOUT"
    elif not result["ok"]:
        verdict = "FAIL"
    elif custom and not result["has_test_summary"]:
        verdict = "NO TEST VERDICT (exit 0, no test-summary line found)"
    else:
        verdict = "PASS"
    note = " (retried --no-sync)" if result.get("retried_no_sync") else ""
    return f"{verdict} (exit {result['exit']}){note} — {result['summary']}"


def _print_cause(result: dict) -> None:
    """Why a run was red, on stderr; stdout stays the verdict line."""
    detail = result.get("failure_section") or result["tail"]
    if detail:
        print(detail, file=sys.stderr)
    if result["stderr_tail"]:
        print(f"--- stderr ---\n{result['stderr_tail']}", file=sys.stderr)


def _refuse(why: str) -> int:
    print(f"{USAGE}\nerror: {why}", file=sys.stderr)
    return 2


def selftest() -> int:
    """The verdict and the deadline on stand-in suites; tests/seeds/test_pytest_run_util.py in the
    scheduler's repository holds the scenarios."""
    with tempfile.TemporaryDirectory() as tmp:
        def suite(code: str, timeout: float = 30) -> dict:
            return run(tmp, cmd=shlex.join([sys.executable, "-c", code]), timeout=timeout)

        green = suite("print('== 3 passed in 0.1s ==')")
        assert green["ok"], green
        assert green["summary"] == "3 passed in 0.1s", green
        red = suite("print('== FAILURES ==\\nE  assert 3 == 4\\n1 failed in 1s'); exit(1)")
        assert (red["ok"], red["exit"]) == (False, 1), red
        assert "assert 3 == 4" in red["failure_section"], red
        slow = suite("import time; print('collected', flush=True); time.sleep(60)", timeout=3)
        assert slow["timed_out"], slow
        assert slow["tail"] == "collected", slow
    print("selftest: ok", file=sys.stderr)
    return 0


def main() -> int:
    p = argparse.ArgumentParser(prog="gu pytest-run", usage=USAGE.removeprefix("usage: "),
                                description="Run a project's tests; report pass/fail.")
    # Optional to the parser only because --selftest takes no path; every other call needs it.
    p.add_argument("repo_path", nargs="?",
                   help="REQUIRED path to the project (repo) root — also the cwd for --cmd")
    p.add_argument("--cmd", default="",
                   help="override the test command (default: uv run --project REPO pytest -q)")
    p.add_argument("--timeout", type=int, default=default_timeout(),
                   help="seconds before the suite is ended (default: this call's own deadline, "
                        "less the grace and a margin, so the timeout is REPORTED with the "
                        "output so far instead of the util being killed; 600 by hand)")
    p.add_argument("--verify-import", action="append", default=[], metavar="NAME=PATH",
                   help="before running the suite, prove `import NAME` resolves under PATH "
                        "(repeatable); a mismatch fails the gate WITHOUT running the suite")
    p.add_argument("--json", action="store_true")
    p.add_argument("--selftest", action="store_true")
    args = p.parse_args()
    if args.selftest:
        return selftest()
    if not args.repo_path:
        return _refuse("REPO_PATH is required — it is also the working directory --cmd runs in, "
                       'e.g. gu pytest-run /path/to/repo --json --cmd "pytest -q tests/x.py"')
    try:
        for spec in args.verify_import:
            parse_import_spec(spec)
    except ValueError as exc:
        return _refuse(str(exc))
    try:
        result = run(args.repo_path, cmd=args.cmd, timeout=args.timeout,
                     verify=args.verify_import)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result))
    else:
        print(verdict_line(result, custom=bool(args.cmd)))
        if not result["ok"]:
            _print_cause(result)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
