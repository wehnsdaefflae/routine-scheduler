"""The backup script's own bookkeeping never costs a backup, and every part of the script parses: it
runs unattended at night, and a part it sources is read only then."""

from __future__ import annotations

import subprocess

import pytest

from backup_builders import BACKUP_PARTS
from deploy_state_builders import DEPLOY


@pytest.mark.parametrize("script", [DEPLOY / "backup.sh", *BACKUP_PARTS], ids=lambda path: path.name)
def test_every_part_of_the_backup_script_is_valid_shell(script):
    """A syntax error in a sourced part would show on the night it is needed."""
    done = subprocess.run(["bash", "-n", str(script)], capture_output=True,
                          text=True, check=False)
    assert done.returncode == 0, done.stderr


def test_an_attempt_that_cannot_be_recorded_does_not_fail_the_backup(tmp_path):
    """The record is a diagnosis, not the protection: with nowhere to write a row the attempt is
    closed and the script goes on, under the same `set -e` it runs with."""
    script = f"""set -euo pipefail
    remove_aged_runs_list() {{ :; }}
    . "{DEPLOY}/backup/attempts.sh"
    begin_attempt local
    end_attempt complete
    echo "went on, in flight: [${{ATTEMPT_TIER}}]"
    """
    for log in (tmp_path / "no-home" / ".control" / "log.jsonl", tmp_path):   # no dir; a dir
        done = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=False,
                              env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path),
                                   "BACKUP_ATTEMPTS_FILE": str(log)})
        assert (done.returncode, done.stdout) == (0, "went on, in flight: []\n"), done.stderr
    assert not (tmp_path / "no-home").exists()
