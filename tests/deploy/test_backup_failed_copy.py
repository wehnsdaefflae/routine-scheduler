"""A copy that fails keeps everything rsync printed (`deploy/backup/said.sh`): the reason is in the
lines before its closing one, which have no shape in common, so a failure that shows a selection
of them can end without naming a single file."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from backup_builders import LOCAL_SSH, REAL_RSYNC, function_body, run_backup, share_root
from deploy_state_builders import DEPLOY, instance_home
from helpers import write_executable

DAY = "2026-10-01"
#: What rsync prints for a file it discarded: no `rsync:` prefix, then its statistics, then the
#: closing line that says only that something went wrong.
REASON = "ERROR: conversations/data.txt failed verification -- update discarded."
CLOSING = "rsync error: some files/attrs were not transferred (see previous errors) (code 23)"
FAILS = (f"echo '{REASON}' >&2; echo 'Number of files: 12'; "
         f"echo 'Total transferred file size: 5 bytes'; echo '{CLOSING}' >&2; exit 23")


def _rsync(when: str) -> str:
    """An rsync that fails, as above, on the call whose arguments hold `when`."""
    return f'#!/bin/sh\ncase "$*" in *{when}*) {FAILS} ;; esac\nexec {REAL_RSYNC} "$@"\n'


@pytest.fixture
def roots(tmp_path) -> Iterator[tuple[Path, Path]]:
    with share_root(tmp_path) as local:
        yield local, local.parent / "offbox" / "rsched-backup"


@pytest.fixture
def night(tmp_path, roots):
    """One night with both tiers on; returns the process and the attempt rows."""
    home = instance_home(tmp_path)
    log = tmp_path / "attempts.jsonl"

    def run(rsync: str, ssh: str = ""):
        write_executable(home.parent / "bin" / "ssh", LOCAL_SSH)
        proc = run_backup(home, roots[0], DAY, rsync=rsync, overrides={
            "MIRROR_ROOT": str(roots[1]), "MIRROR_SSH": ssh, "BACKUP_ATTEMPTS_FILE": str(log)})
        return proc, [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]

    return run


def _said(folder: Path, printed: str, **settings: str) -> subprocess.CompletedProcess:
    """`keep_rsync_said` alone, for a failed off-box copy of `DAY`; prints the attempt's note."""
    script = (f'. "{DEPLOY}/backup/said.sh"; SAID_DIR="$1"; TODAY={DAY}; '
              'keep_rsync_said offbox nas 23 "$2"; said_note "rsync exit 23"')
    return subprocess.run(["bash", "-c", script, "bash", str(folder), printed], text=True,
                          env={"PATH": "/usr/bin:/bin", **settings}, capture_output=True,
                          timeout=30, check=True)


@pytest.mark.parametrize("ssh", ["", "nas-under-test"], ids=["share", "ssh"])
def test_a_failed_offbox_copy_keeps_every_line_rsync_printed(night, roots, ssh):
    proc, rows = night(_rsync("--delete-excluded"), ssh)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    kept = roots[0] / "failed-copies" / f"{DAY}-offbox.log"
    text = kept.read_text(encoding="utf-8")
    assert REASON in text and CLOSING in text and "Number of files: 12" in text
    assert "rsync exit 23" in text.splitlines()[0]
    assert REASON in proc.stderr and str(kept) in proc.stderr
    assert "Number of files" not in proc.stderr, "its statistics are in the file, not the log"
    assert [(row["tier"], row["outcome"]) for row in rows] == [("local", "complete"),
                                                               ("offbox", "failed")]
    assert rows[1]["note"].startswith("rsync exit 23") and rows[1]["note"].endswith(str(kept))


def test_a_home_that_does_not_copy_keeps_what_rsync_printed_about_it(night, roots):
    proc, rows = night(_rsync('"/./conversations/"'))
    assert proc.returncode == 1
    kept = roots[0] / "failed-copies" / f"{DAY}-local.log"
    head, *rest = kept.read_text(encoding="utf-8").splitlines()
    assert "conversations" in head and "rsync exit 23" in head
    assert REASON in rest
    assert REASON in proc.stderr
    assert rows[0]["note"].endswith(str(kept))


def test_the_log_shows_the_first_lines_and_counts_the_rest(tmp_path):
    printed = "\n".join([*(f"ERROR: file {n} failed verification" for n in range(20)),
                         "", "Number of files: 40", "sent 12 bytes  received 3 bytes", CLOSING])
    proc = _said(tmp_path / "kept", printed, SAID_LINES="3")
    shown = [line.strip() for line in proc.stderr.splitlines()]
    assert shown[:3] == [f"ERROR: file {n} failed verification" for n in range(3)]
    assert shown[3] == "… and 18 more line(s)", "17 more errors and the closing line"
    assert (tmp_path / "kept" / f"{DAY}-offbox.log").read_text(encoding="utf-8").count(
        "failed verification") == 20


def test_a_second_failure_the_same_day_is_added_to_the_file(tmp_path):
    _said(tmp_path, "the first attempt's reason")
    _said(tmp_path, "the rerun's reason")
    text = (tmp_path / f"{DAY}-offbox.log").read_text(encoding="utf-8")
    assert "the first attempt's reason" in text and "the rerun's reason" in text
    assert text.count("rsync exit 23") == 2


def test_a_folder_that_cannot_be_written_costs_the_file_and_not_the_lines(tmp_path):
    """The night's outcome is the copy's, never the bookkeeping's."""
    in_the_way = tmp_path / "failed-copies"
    in_the_way.write_text("a file where the folder belongs", encoding="utf-8")
    proc = _said(in_the_way, REASON)
    assert REASON in proc.stderr and "could not be kept" in proc.stderr
    assert proc.stdout == "rsync exit 23", "a note names no file that was not written"


def test_the_oldest_files_leave(tmp_path):
    for day in ("2026-07-01", "2026-08-01", "2026-09-01"):
        (tmp_path / f"{day}-offbox.log").write_text("an earlier night", encoding="utf-8")
    _said(tmp_path, REASON, SAID_KEEP="2")
    assert sorted(path.name for path in tmp_path.iterdir()) == ["2026-09-01-offbox.log",
                                                               f"{DAY}-offbox.log"]


def test_no_pipeline_prints_the_lines():
    """journald files a line under its unit by the writer's cgroup; a pipeline's last process is
    gone by then, and the line is missing from `journalctl -u`."""
    printing = [line for line in function_body("keep_rsync_said").splitlines() if ">&2" in line]
    assert printing and all(line.lstrip().startswith(("printf ", "if ")) and "|" not in line
                            for line in printing), printing
