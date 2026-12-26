"""The backup's shell and systemd files against the watch that judges them: the same time bound, the
same stamps, and a failure notice that works while the daemon is down.
"""

from __future__ import annotations

from rsched.readmodels import backup_state
from tree_index import ROOT

DEPLOY = ROOT / "deploy"

#: The longest attempt the instance has recorded as COMPLETE, in hours, from its own
#: `.control/backup-attempts.jsonl`. Raise it when a longer healthy night is measured, and the
#: bound with it.
LONGEST_HEALTHY_ATTEMPT_HOURS = 4.37


def test_the_attempt_bound_is_the_units_time_limit():
    """Shorter than the unit, the bound calls a running backup failed; longer, it reports a killed
    night hours late."""
    backup = (DEPLOY / "rsched-backup.service").read_text(encoding="utf-8")
    assert f"TimeoutStartSec={backup_state.ATTEMPT_BOUND_HOURS}h" in backup.splitlines()
    assert f'> "${{ROOT}}/{backup_state.STARTED_STAMP}"' in \
        (DEPLOY / "backup.sh").read_text(encoding="utf-8")


def test_the_attempt_bound_outlives_the_longest_healthy_attempt():
    """Under it, every healthy night would be filed as a failed one, and an alarm that fires on
    healthy behaviour teaches its reader to ignore the one that matters."""
    assert backup_state.ATTEMPT_BOUND_HOURS > LONGEST_HEALTHY_ATTEMPT_HOURS, (
        f"the bound ({backup_state.ATTEMPT_BOUND_HOURS}h) is not longer than the longest "
        f"attempt that COMPLETED ({LONGEST_HEALTHY_ATTEMPT_HOURS}h), so a healthy night reads "
        "as a failed one — raise both the bound and the unit's TimeoutStartSec, and mind that "
        "the off-box tier starts at 01:01 while another service reads the same share from 07:15")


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
