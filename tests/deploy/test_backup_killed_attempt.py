"""A backup night cut short by the unit's own bound leaves a `killed` row for the tier that was
running, so a reader can tell it from one that never ran. The signal goes to the process GROUP
because systemd's `KillMode=control-group` sends it there: it kills the rsync, bash's wait returns
and the trap runs. A signal to bash ALONE leaves the trap pending behind the foreground child and
records nothing."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

import pytest

from backup_builders import REAL_DATE, REAL_RSYNC, function_body, share_root
from deploy_state_builders import DEPLOY, instance_home, script_env
from helpers import write_executable
from rsched.readmodels.backup_state import ATTEMPTS_FILE, attempt_detail

#: What answers `date +%F`, ahead of whatever else a stubbed `date` does.
DATE_STUB = '#!/bin/sh\n[ "$*" = "+%F" ] && { echo 2026-11-24; exit 0; }\n'


class Night(NamedTuple):
    """Where one night of the script works and leaves its traces."""
    local: Path
    offbox: Path
    attempts: Path
    #: What a stub touches once the script has reached the step it holds open.
    reached: Path

    def rows(self) -> list[dict]:
        if not self.attempts.is_file():
            return []
        lines = self.attempts.read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines if line.strip()]

    def outcomes(self) -> list[tuple[str, str]]:
        return [(row["tier"], row["outcome"]) for row in self.rows()]


@pytest.fixture
def night(tmp_path):
    with share_root(tmp_path) as local:
        yield Night(local, local.parent / "offbox" / "rsched-backup", tmp_path / "attempts.jsonl",
                    tmp_path / "reached")


@pytest.fixture
def start(tmp_path, night):
    """Start the real script in a session of its OWN, so a test can signal its whole group, with
    `stubs` ahead of the real commands on its PATH. Teardown ends it and closes its pipes, which
    stay open because no test here calls `communicate()`."""
    home, started = instance_home(tmp_path), []

    def run(stubs: dict[str, str], *, offbox: bool = True, **overrides: str) -> subprocess.Popen:
        for name, body in {"date": f'{DATE_STUB}exec {REAL_DATE} "$@"\n', **stubs}.items():
            write_executable(home.parent / "bin" / name, body)
        env = {**script_env(home), "GC_REPOS": "0", **overrides,
               "MIRROR_ROOT": str(night.offbox) if offbox else "",
               "BACKUP_LOCK": str(home.parent / "backup.lock"),
               "BACKUP_ATTEMPTS_FILE": str(night.attempts)}
        env["PATH"] = f"{home.parent / 'bin'}{os.pathsep}{env['PATH']}"
        assert "/mnt/" not in env["MIRROR_ROOT"] + str(night.local), "never a live share"
        started.append(subprocess.Popen(
            ["bash", str(DEPLOY / "backup.sh"), str(night.local)], env=env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True))
        return started[-1]

    yield run
    for proc in started:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=30)
        proc.stdout.close()
        proc.stderr.close()


def _appears(path: Path, timeout: float = 60.0) -> bool:
    deadline = time.monotonic() + timeout
    while not path.is_file() and time.monotonic() < deadline:
        time.sleep(0.05)
    return path.is_file()


def _hanging_offbox_rsync(_night: Night) -> dict[str, str]:
    """The LOCAL tier's rsync is the real one; `--delete-excluded` is the off-box call's own."""
    return {"rsync": f'#!/bin/sh\ncase "$*" in *--delete-excluded*) sleep 300 ;; esac\n'
                     f'exec {REAL_RSYNC} "$@"\n'}


def _hanging_local_stamp(_night: Night) -> dict[str, str]:
    return {"date": f'{DATE_STUB}[ "$*" = "-Iseconds" ] && sleep 300\nexec {REAL_DATE} "$@"\n'}


def _hanging_offbox_stamp(night: Night) -> dict[str, str]:
    """The first `date -Iseconds` after the local tier's row is the one filling this stamp."""
    return {"date": f'{DATE_STUB}[ "$*" = "-Iseconds" ] && '
                    f'[ -s {shlex.quote(str(night.attempts))} ] && sleep 300\n'
                    f'exec {REAL_DATE} "$@"\n'}


def _hanging_ssh_prepare(night: Night) -> dict[str, str]:
    """Runs the far-end snippet HERE, dropping ssh's flags and the host, and hangs after the first
    one: the far end is stamped and the round trip has not returned."""
    held = shlex.quote(str(night.reached))
    return {"ssh": '#!/bin/sh\nwhile [ $# -gt 0 ]; do\n'
                   '  case "$1" in -o|-i) shift 2 ;; -*) shift ;; *) break ;; esac\ndone\nshift\n'
                   f'if [ "$1" = "sh" ] && [ ! -e {held} ]; then\n'
                   f'  "$@"; rc=$?; : > {held}; sleep 300; exit $rc\nfi\nexec "$@"\n'}


def _hanging_reach(tier: str) -> Callable[[Night], dict[str, str]]:
    """An autofs mount attaches on the first access, and a wedged disk or NAS hangs right there."""
    def stubs(night: Night) -> dict[str, str]:
        return {"ls": f'#!/bin/sh\nif [ "$1" = {shlex.quote(str(getattr(night, tier).parent))} ]\n'
                      f'then : > {shlex.quote(str(night.reached))}; sleep 300; fi\n'
                      f'exec {shutil.which("ls")} "$@"\n'}
    return stubs


STAMP = ".rsched-backup-started"
LOCAL_KILLED = [("local", "killed")]
OFFBOX_KILLED = [("local", "complete"), ("offbox", "killed")]


@pytest.mark.parametrize(("hanging", "marker", "expected", "env"), [
    (_hanging_reach("local"), "reached", LOCAL_KILLED, {}),
    (_hanging_local_stamp, "local", LOCAL_KILLED, {}),
    (_hanging_reach("offbox"), "reached", OFFBOX_KILLED, {}),
    (_hanging_offbox_stamp, "offbox", OFFBOX_KILLED, {}),
    (_hanging_ssh_prepare, "offbox", OFFBOX_KILLED, {"MIRROR_SSH": "nas-under-test"}),
    (_hanging_offbox_rsync, "offbox", OFFBOX_KILLED, {}),
], ids=["the local disk attaching", "the local stamp", "the share attaching", "the off-box stamp",
        "the ssh prepare", "the off-box copy"])
def test_a_night_killed_anywhere_records_the_tier_that_was_running(night, start, hanging, marker,
                                                                   expected, env):
    """Reaching a target is already the attempt, so from there on a signal owes a row, with the
    elapsed seconds and the cause. The tier that finished keeps its own completion and is not
    blamed, and the unit still sees a failure."""
    proc = start(hanging(night), **env)
    where = night.reached if marker == "reached" else getattr(night, marker) / STAMP
    assert _appears(where), "the script never reached the step, so the signal lands elsewhere"
    os.killpg(proc.pid, signal.SIGTERM)
    proc.wait(timeout=60)
    assert night.outcomes() == expected
    killed = night.rows()[-1]
    assert "SIGTERM" in killed["note"] and killed["elapsed_s"] >= 0
    assert proc.returncode != 0, "a killed night was reported as a success"


def test_a_signal_during_the_local_tiers_own_record_does_not_add_a_killed_row(night, start,
                                                                              tmp_path):
    """The local row is on disk but its writer has not returned when the signal reaches the whole
    group. The attempt completed and has its row, so the handler owes it no second one, and the
    script still dies of the signal, once the record is closed."""
    release = tmp_path / "release"
    proc = start({"python3": f'#!/bin/sh\n{shlex.quote(sys.executable)} "$@"\nrc=$?\n'
                             f': > {shlex.quote(str(night.reached))}\n'
                             f'while [ ! -e {shlex.quote(str(release))} ]; do sleep 0.05; done\n'
                             'exit $rc\n'}, offbox=False)
    assert _appears(night.reached), "the local tier never recorded its row"
    os.killpg(proc.pid, signal.SIGTERM)
    release.touch()
    proc.wait(timeout=60)
    assert night.outcomes() == [("local", "complete")]
    assert proc.returncode == -signal.SIGTERM, "the held signal was lost"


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
    successful one. The handler removes itself and re-signals its own process."""
    body = function_body("on_terminated")
    assert 'trap - "${signal}"' in body
    assert 'kill -"${signal}" "$$"' in body
