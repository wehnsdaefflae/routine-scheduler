"""The backup's shell and systemd files against the watch that judges them: the same time bound, the
same stamps, and a failure notice that works while the daemon is down.
"""

from __future__ import annotations

from rsched.readmodels import backup_state
from tree_index import ROOT

DEPLOY = ROOT / "deploy"

def test_the_unit_has_no_time_limit_and_the_script_ends_itself():
    """A limit on the unit cuts a copy that is slow and still advancing. What ends a run is in the
    script: a copy's stall limit, and the guard over everything that is no copy."""
    backup = (DEPLOY / "rsched-backup.service").read_text(encoding="utf-8")
    assert [line for line in backup.splitlines() if line.startswith("TimeoutStartSec=")] == [
        "TimeoutStartSec=infinity"]
    script = (DEPLOY / "backup.sh").read_text(encoding="utf-8")
    assert '"--timeout=${STALL_S}"' in script and "\nstart_guard\n" in script


def test_the_watch_reads_the_stamps_and_the_heartbeat_the_script_writes():
    """The watch tells a running attempt from a dead one by the heartbeat alone, so the two must
    name one file."""
    assert f'> "${{ROOT}}/{backup_state.STARTED_STAMP}"' in \
        (DEPLOY / "backup.sh").read_text(encoding="utf-8")
    guard = (DEPLOY / "backup" / "guard.sh").read_text(encoding="utf-8")
    assert f"routines/.control/{backup_state.ALIVE_FILE}}}" in guard


def test_the_failure_unit_exists_and_the_backup_unit_starts_it():
    """Its credentials come from the instance's own store, and a missing topic is not a second
    failure."""
    unit = (DEPLOY / "rsched-backup-failed.service").read_text(encoding="utf-8")
    backup = (DEPLOY / "rsched-backup.service").read_text(encoding="utf-8")
    assert "OnFailure=rsched-backup-failed.service" in backup
    assert "EnvironmentFile=-%h/.config/routine-scheduler/secrets.env" in unit
    assert "NTFY_URL" in unit and "NTFY_TOPIC" in unit
    assert "exit 0" in unit            # no topic set → says so, does not fail
    assert "ntfy.sh" not in unit       # the URL comes from the store, never hardcoded


def test_the_push_commands_dollars_reach_bash_not_systemd():
    """systemd expands `${VAR}` itself and cannot parse every form bash can, which leaves curl
    without a host: each `$` and `%` in the command is doubled."""
    unit = (DEPLOY / "rsched-backup-failed.service").read_text(encoding="utf-8")
    command = unit[unit.index("ExecStart="):].split("\n\n", 1)[0]
    assert "$" not in command.replace("$$", ""), command
    assert "%" not in command.replace("%%", ""), command
