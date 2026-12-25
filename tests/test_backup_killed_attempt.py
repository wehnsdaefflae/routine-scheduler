"""The backup outcome that HAPPENS is the one that is recorded: a night cut short by the unit's
own bound leaves a `killed` row, so a reader can tell it from one that never ran.
These tests signal the process GROUP because that is what systemd's default
`KillMode=control-group` does: it kills the rsync, bash's wait returns and the trap runs. A signal
delivered to bash ALONE leaves the trap pending behind the foreground child and records nothing.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from backup_builders import REAL_DATE, REAL_RSYNC, SHM, function_body
from deploy_state_builders import DEPLOY, _env, _home
from helpers import write_executable
from rsched.readmodels.backup_state import ATTEMPTS_FILE, attempt_detail

BACKUP_SH = DEPLOY / "backup.sh"

#: An rsync stub that hands the LOCAL tier's call to the real rsync and HANGS on the off-box
#: one, so the night is killed inside the off-box copy. `--delete-excluded` is the
#: off-box call's own flag (the local tier never passes it).
HANGING_OFFBOX_RSYNC = f"""#!/bin/sh
for arg in "$@"; do
  if [ "$arg" = "--delete-excluded" ]; then
    echo "offbox rsync hanging, as the NAS does" >&2
    sleep 300
    exit 0
  fi
done
exec {REAL_RSYNC} "$@"
"""


@pytest.fixture
def home(tmp_path) -> Path:
    return _home(tmp_path)


def _roots(tmp_path: Path):
    """A local tier and an off-box one, on a filesystem apart from the HOME's."""
    if REAL_RSYNC is None:
        pytest.skip("backup.sh copies with rsync, which this host does not have")
    if not SHM.is_dir() or not os.access(SHM, os.W_OK) \
            or SHM.stat().st_dev == tmp_path.stat().st_dev:
        pytest.skip("needs a writable filesystem apart from tmp_path for the backup roots")
    base = Path(tempfile.mkdtemp(prefix="rsched-killed-test-", dir=SHM))
    return base, base / "local" / "rsched-backup", base / "offbox" / "rsched-backup"


def _rows(attempts: Path) -> list[dict]:
    if not attempts.is_file():
        return []
    return [json.loads(line) for line in attempts.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def _start(home: Path, root: Path, attempts: Path, rsync: str | None = None,
           overrides: dict[str, str] | None = None,
           stubs: dict[str, str] | None = None) -> subprocess.Popen:
    """The real script, in a session of its OWN so the test can signal its whole group. `stubs`
    are commands put ahead of the real ones on its PATH, by name."""
    bin_dir = home.parent / "bin"
    write_executable(bin_dir / "date",
                     f'#!/bin/sh\n[ "$*" = "+%F" ] && {{ echo 2026-11-24; exit 0; }}\n'
                     f'exec {REAL_DATE} "$@"\n')
    if rsync is None:
        (bin_dir / "rsync").unlink(missing_ok=True)
    else:
        write_executable(bin_dir / "rsync", rsync)
    for name, body in (stubs or {}).items():
        write_executable(bin_dir / name, body)
    env = {**_env(home), **(overrides or {})}
    env["PATH"] = f"{bin_dir}{os.pathsep}{env['PATH']}"
    env["BACKUP_LOCK"] = str(home.parent / "backup.lock")
    env["BACKUP_ATTEMPTS_FILE"] = str(attempts)
    env.setdefault("MIRROR_ROOT", "")
    env.setdefault("GC_REPOS", "0")
    assert "/mnt/" not in env["MIRROR_ROOT"] + str(root), "a test may never reach a live share"
    return subprocess.Popen(["bash", str(BACKUP_SH), str(root)], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            start_new_session=True)


def _stop(proc: subprocess.Popen) -> None:
    """End `proc` and CLOSE ITS PIPES. The pipes are the part worth a helper: this suite drives
    the script to a signal rather than to `communicate()`, so the two stream objects are still
    open at teardown — and pytest's `unraisableexception` plugin promotes the resulting
    `ResourceWarning` into a test failure that names no assertion at all.
    """
    if proc.poll() is None:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=30)
    for stream in (proc.stdout, proc.stderr):
        if stream is not None:
            stream.close()


def _wait_for(predicate, timeout: float = 60.0, interval: float = 0.25):
    """Poll `predicate` until it answers truthily, and return that answer."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        answer = predicate()
        if answer:
            return answer
        time.sleep(interval)
    return predicate()


def test_a_night_killed_at_the_units_bound_is_recorded_as_killed(home, tmp_path):
    """The off-box tier is inside its rsync when systemd's timeout fires,
    and the record must say so — with the tier, the elapsed seconds and the cause — instead of
    holding only the local tier's row and leaving the night indistinguishable from one where the
    off-box step never ran."""
    base, local, offbox = _roots(tmp_path)
    attempts = tmp_path / "attempts.jsonl"
    proc = _start(home, local, attempts, rsync=HANGING_OFFBOX_RSYNC,
                  overrides={"MIRROR_ROOT": str(offbox)})
    try:
        # Wait until the off-box rsync is the thing running: its own row cannot exist yet, and the
        # local tier's must, or the signal would be testing a different moment.
        assert _wait_for(lambda: [r for r in _rows(attempts) if r["tier"] == "local"]), \
            "the local tier never completed, so this test never reached the off-box attempt"
        assert _wait_for((offbox / ".rsched-backup-started").is_file), \
            "the off-box attempt never started, so the signal would land somewhere else"
        os.killpg(proc.pid, signal.SIGTERM)          # exactly what systemd's KillMode does
        proc.wait(timeout=60)
        killed = _wait_for(lambda: [r for r in _rows(attempts) if r["outcome"] == "killed"])
        assert killed, f"a killed night recorded no row: {_rows(attempts)}"
        row = killed[-1]
        assert row["tier"] == "offbox", row
        assert row["elapsed_s"] >= 0, row
        assert "SIGTERM" in row["note"], row
        # And the unit must still see a failure: a handler that swallowed the signal would turn a
        # killed night into a reported success, which is worse than not recording it.
        assert proc.returncode != 0, "the script exited 0 after being terminated"
    finally:
        _stop(proc)
        shutil.rmtree(base, ignore_errors=True)


def test_the_local_tier_is_not_blamed_for_a_night_killed_off_box(home, tmp_path):
    """One row per tier per attempt: the local tier records its OWN completion and the killed row
    names the tier that was actually running, so a reader is never told the completed local
    snapshot was cut short. This proves the ATTRIBUTION only: an attempt left open after its end
    would pass here, and
    `test_ending_an_attempt_closes_it_even_when_its_row_could_not_be_written` is what refuses it.
    """
    base, local, offbox = _roots(tmp_path)
    attempts = tmp_path / "attempts.jsonl"
    proc = _start(home, local, attempts, rsync=HANGING_OFFBOX_RSYNC,
                  overrides={"MIRROR_ROOT": str(offbox)})
    try:
        # The off-box attempt's own stamp, not the local tier's row: that row appears while the
        # script is still closing the local attempt, before any off-box one exists to be killed.
        assert _wait_for((offbox / ".rsched-backup-started").is_file), \
            "the off-box attempt never started, so the signal would land somewhere else"
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=60)
        rows = _rows(attempts)
        assert [r["tier"] for r in rows if r["outcome"] == "killed"] == ["offbox"], rows
        local_rows = [r for r in rows if r["tier"] == "local"]
        assert len(local_rows) == 1, f"the local tier was recorded twice: {rows}"
        assert local_rows[0]["outcome"] == "complete", local_rows
    finally:
        _stop(proc)
        shutil.rmtree(base, ignore_errors=True)


def test_a_signal_during_the_local_tiers_own_record_does_not_add_a_killed_row(home, tmp_path):
    """The local row is on disk but its writer has not returned when the signal reaches the whole
    group. The attempt completed and has its row, so the handler owes it no second one — and the
    script still dies of the signal, once the record is closed."""
    base, local, _ = _roots(tmp_path)
    attempts = tmp_path / "attempts.jsonl"
    written, release = tmp_path / "row-written", tmp_path / "release"
    holding_python = (f'#!/bin/sh\n{shlex.quote(sys.executable)} "$@"\nrc=$?\n'
                      f': > {shlex.quote(str(written))}\n'
                      f'while [ ! -e {shlex.quote(str(release))} ]; do sleep 0.05; done\n'
                      f'exit $rc\n')
    proc = _start(home, local, attempts, stubs={"python3": holding_python})
    try:
        assert _wait_for(written.is_file), "the local tier never recorded its row"
        os.killpg(proc.pid, signal.SIGTERM)
        release.touch()
        proc.wait(timeout=60)
        rows = _rows(attempts)
        assert [(r["tier"], r["outcome"]) for r in rows] == [("local", "complete")], rows
        assert proc.returncode == -signal.SIGTERM, "the held signal was lost"
    finally:
        _stop(proc)
        shutil.rmtree(base, ignore_errors=True)


def test_an_offbox_attempt_killed_while_it_writes_its_stamp_is_recorded(home, tmp_path):
    """The stamp says an off-box attempt started, so from the moment it exists a signal must leave
    a row. The stub hangs the `date` that fills the off-box stamp, which is the first
    `date -Iseconds` after the local tier's row."""
    base, local, offbox = _roots(tmp_path)
    attempts = tmp_path / "attempts.jsonl"
    hanging_date = (f'#!/bin/sh\n[ "$*" = "+%F" ] && {{ echo 2026-11-24; exit 0; }}\n'
                    f'[ "$*" = "-Iseconds" ] && [ -s {shlex.quote(str(attempts))} ] && sleep 300\n'
                    f'exec {REAL_DATE} "$@"\n')
    proc = _start(home, local, attempts, stubs={"date": hanging_date},
                  overrides={"MIRROR_ROOT": str(offbox)})
    try:
        assert _wait_for((offbox / ".rsched-backup-started").is_file), \
            "the off-box attempt never started"
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=60)
        rows = _rows(attempts)
        assert [(r["tier"], r["outcome"]) for r in rows] == [
            ("local", "complete"), ("offbox", "killed")], rows
    finally:
        _stop(proc)
        shutil.rmtree(base, ignore_errors=True)


#: An ssh stub that runs the far-end snippet HERE (dropping ssh's flags and the host, as the
#: off-box ssh suite's stub does) and then hangs inside the PREPARE session — after that snippet
#: has written the far end's `.rsched-backup-started`, which is the moment an off-box attempt
#: exists. Later sessions run normally, so only the prepare window is held open.
HANGING_PREPARE_SSH = """#!/bin/sh
while [ $# -gt 0 ]; do
  case "$1" in
    -o|-i) shift 2 ;;
    -*) shift ;;
    *) break ;;
  esac
done
shift
if [ "$1" = "sh" ] && [ ! -e "${PREPARE_HELD}" ]; then
  "$@"
  rc=$?
  : > "${PREPARE_HELD}"
  sleep 300
  exit $rc
fi
exec "$@"
"""


def test_an_offbox_attempt_killed_during_its_ssh_prepare_is_recorded(home, tmp_path):
    """The prepare step is an ssh round trip that STAMPS the far end, so a kill before it returns
    must leave a row too: the far end says an attempt started, and the record must agree."""
    base, local, offbox = _roots(tmp_path)
    attempts, held = tmp_path / "attempts.jsonl", tmp_path / "prepare-held"
    proc = _start(home, local, attempts,
                  stubs={"ssh": HANGING_PREPARE_SSH},
                  overrides={"MIRROR_ROOT": str(offbox), "MIRROR_SSH": "nas-under-test",
                             "PREPARE_HELD": str(held)})
    try:
        assert _wait_for((offbox / ".rsched-backup-started").is_file), \
            "the off-box prepare never stamped the far end, so the signal lands elsewhere"
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=60)
        rows = _rows(attempts)
        killed = [r for r in rows if r["outcome"] == "killed"]
        assert killed, f"a night killed inside the off-box prepare recorded no row: {rows}"
        assert killed[-1]["tier"] == "offbox", killed
        assert "SIGTERM" in killed[-1]["note"], killed
    finally:
        _stop(proc)
        shutil.rmtree(base, ignore_errors=True)


@pytest.mark.parametrize(("tier", "expected"), [
    ("local", [("local", "killed")]),
    ("offbox", [("local", "complete"), ("offbox", "killed")]),
])
def test_an_attempt_killed_while_its_target_attaches_is_recorded(home, tmp_path, tier, expected):
    """Reaching the target is already the attempt: an autofs mount attaches on that first access,
    and a wedged disk or NAS hangs right there, before the mount check and the stamp."""
    base, local, offbox = _roots(tmp_path)
    attempts, reached = tmp_path / "attempts.jsonl", tmp_path / "share-reached"
    target = {"local": local, "offbox": offbox}[tier]
    hanging_ls = (f'#!/bin/sh\nif [ "$1" = {shlex.quote(str(target.parent))} ]; then\n'
                  f'  : > {shlex.quote(str(reached))}; sleep 300\nfi\n'
                  f'exec {shutil.which("ls")} "$@"\n')
    proc = _start(home, local, attempts, stubs={"ls": hanging_ls},
                  overrides={"MIRROR_ROOT": str(offbox)})
    try:
        assert _wait_for(reached.is_file), "the script never reached for its target"
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=60)
        rows = _rows(attempts)
        assert [(r["tier"], r["outcome"]) for r in rows] == expected, rows
    finally:
        _stop(proc)
        shutil.rmtree(base, ignore_errors=True)


def test_a_local_attempt_killed_while_it_writes_its_stamp_is_recorded(home, tmp_path):
    """The local tier keeps the same order: once its stamp exists, a signal leaves a row."""
    base, local, _ = _roots(tmp_path)
    attempts = tmp_path / "attempts.jsonl"
    hanging_date = (f'#!/bin/sh\n[ "$*" = "+%F" ] && {{ echo 2026-11-24; exit 0; }}\n'
                    f'[ "$*" = "-Iseconds" ] && sleep 300\nexec {REAL_DATE} "$@"\n')
    proc = _start(home, local, attempts, stubs={"date": hanging_date})
    try:
        assert _wait_for((local / ".rsched-backup-started").is_file), "no attempt was stamped"
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=60)
        rows = _rows(attempts)
        assert [(r["tier"], r["outcome"]) for r in rows] == [("local", "killed")], rows
    finally:
        _stop(proc)
        shutil.rmtree(base, ignore_errors=True)


@pytest.mark.parametrize("transport", ["mirror_offbox_share", "mirror_offbox_ssh"])
def test_the_offbox_attempt_begins_before_anything_else_happens(transport):
    """The ORDER itself, read off the source: the attempt is opened by the first statement after
    the declarations, so whatever contact with the far end a later change adds, it cannot come
    first. Naming the contacts instead would miss the next one."""
    statements = [line.strip() for line in function_body(transport).splitlines()
                  if line.strip() and not line.strip().startswith("#")]
    declarations = [line for line in statements if line.startswith("local ")]
    assert not any("$(" in line or "`" in line for line in declarations), declarations
    assert statements[len(declarations)] == "begin_attempt offbox", statements[:4]


def test_a_refused_offbox_target_is_recorded_rather_than_silent(home, tmp_path):
    """An unmounted share is refused before any rsync, and the refusal owes a row: without one the
    file reads exactly as it does for a night where no off-box tier was configured. A reader has
    to be able to tell "the share was not there" from "there is nothing to say"."""
    base, local, _ = _roots(tmp_path)
    attempts = tmp_path / "attempts.jsonl"
    doomed = tmp_path / "not-a-disk" / "rsched-backup"          # on the HOME's own filesystem
    proc = _start(home, local, attempts, overrides={"MIRROR_ROOT": str(doomed)})
    try:
        _out, err = proc.communicate(timeout=120)
        assert proc.returncode == 0, f"an off-box refusal must not fail the night:\n{err}"
        rows = _rows(attempts)
        refused = [r for r in rows if r["outcome"] == "refused"]
        assert refused, f"a refused off-box target recorded nothing: {rows}"
        assert refused[-1]["tier"] == "offbox", refused
        assert "mounted" in refused[-1]["note"], refused
    finally:
        _stop(proc)
        shutil.rmtree(base, ignore_errors=True)


def test_the_clause_a_run_reads_names_a_cut_short_night_for_what_it_is(tmp_path):
    """The point of the record is the sentence a run can read. `killed` has to reach it with its
    cause, because "failed after 21600s" and "killed at the unit's bound after 21600s" lead to
    different remedies — one is a broken share, the other a bound that is too short."""
    path = tmp_path / ".control" / ATTEMPTS_FILE
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"at": "2026-11-24T07:13:20+01:00", "tier": "offbox",
                                "outcome": "killed", "elapsed_s": 21479,
                                "note": "SIGTERM — the attempt was cut short, not finished "
                                        "(the unit's own bound)"}) + "\n", encoding="utf-8")
    clause = attempt_detail("off-box", tmp_path)
    assert "killed" in clause
    assert "21479s" in clause
    assert "cut short" in clause


def test_ending_an_attempt_closes_it_even_when_its_row_could_not_be_written():
    """The open attempt is what the signal handler reads, so one left open after its end would be
    recorded a second time, as killed. The last thing `end_attempt` does is close it,
    unconditionally."""
    assert function_body("end_attempt").splitlines()[-1] == '  ATTEMPT_TIER=""'


def test_the_handler_re_raises_the_signal_it_handled():
    """A trap that returns normally makes bash exit 0, and systemd would read a killed night as a
    successful one — no OnFailure push, no failed unit, and the health watch left to notice the
    staleness days later. The handler removes itself and re-signals its own process."""
    body = function_body("on_terminated")
    assert 'trap - "${signal}"' in body
    assert 'kill -"${signal}" "$$"' in body
