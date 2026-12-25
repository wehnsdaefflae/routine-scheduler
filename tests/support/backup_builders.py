"""The backup script's rig: a real `deploy/backup.sh` night on a fake HOME, against a backup root on a
second filesystem, and the readers of the snapshots and leftovers it wrote."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path

import pytest

from deploy_state_builders import DEPLOY, _env
from helpers import write_executable

SHM = Path("/dev/shm")  # noqa: S108 — a second FILESYSTEM is the point; mkdtemp makes the dir


REAL_DATE, REAL_RSYNC = shutil.which("date"), shutil.which("rsync")

#: The backup script: its entry point, and the parts it sources from `deploy/backup/`.
BACKUP_PARTS = sorted((DEPLOY / "backup").glob("*.sh"))


def backup_source() -> str:
    """The whole backup script as text, for the properties only its source can show."""
    return "\n".join(path.read_text(encoding="utf-8")
                     for path in [*BACKUP_PARTS, DEPLOY / "backup.sh"])


def function_body(name: str) -> str:
    """The text of the backup script's function `name`, between its opening and closing line."""
    source = backup_source()
    body = source[source.index(f"\n{name}() ") + 1:]
    return body[body.index("\n") + 1:min(body.index(end) for end in ("\n}\n", "\n)\n")
                                        if end in body)]


@contextmanager
def share_root(tmp_path: Path) -> Iterator[Path]:
    """The backup root, on a filesystem apart from tmp_path (where the HOME lives). A builder
    rather than the fixture itself: `tests/deploy/test_backup_resume.py` needs the same root, and
    IMPORTING a fixture makes every test taking it read as a redefinition (ruff F811)."""
    if REAL_RSYNC is None:
        pytest.skip("backup.sh copies with rsync, which this host does not have")
    if not SHM.is_dir() or not os.access(SHM, os.W_OK) \
            or SHM.stat().st_dev == tmp_path.stat().st_dev:
        pytest.skip("needs a writable filesystem apart from tmp_path for the backup root")
    share = Path(tempfile.mkdtemp(prefix="rsched-backup-test-", dir=SHM))
    try:
        yield share / "rsched-backup"
    finally:
        shutil.rmtree(share, ignore_errors=True)


def _backup(home: Path, root: Path, today: str, rsync: str | None = None,
            overrides: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    """One run of the real script on the day `today` — a stub answers `date +%F` and hands every
    other call to the real date — optionally through an `rsync` stub, and with `overrides` merged
    over the script's environment (the hard-link alarm's two bounds are overridable so the
    arithmetic can be driven without writing a gigabyte of real bytes)."""
    bin_dir = home.parent / "bin"
    write_executable(
        bin_dir / "date",
        f'#!/bin/sh\n[ "$*" = "+%F" ] && {{ echo {today}; exit 0; }}\nexec {REAL_DATE} "$@"\n')
    if rsync is None:
        (bin_dir / "rsync").unlink(missing_ok=True)
    else:
        write_executable(bin_dir / "rsync", rsync)
    env = {**_env(home), **(overrides or {})}
    env["PATH"] = f"{bin_dir}{os.pathsep}{env['PATH']}"
    # A lock of the test's OWN: the script's default is the host's /tmp, which the engine
    # container shares, so a gate running this held the real nightly's lock (2026-11-09).
    env["BACKUP_LOCK"] = str(home.parent / "backup.lock")
    # And NO off-box tier unless the test names one: unset, the script mirrors to the LIVE NAS
    # share, and every gate since 2026-11-05 wrote its fake homes there (2026-11-09).
    env.setdefault("MIRROR_ROOT", "")
    assert "/mnt/" not in env["MIRROR_ROOT"] + str(root), "a test may never reach a live share"
    return subprocess.run(["bash", str(DEPLOY / "backup.sh"), str(root)], env=env,
                          capture_output=True, text=True, timeout=120, check=False)


def _ok(proc: subprocess.CompletedProcess) -> None:
    assert proc.returncode == 0, proc.stdout + proc.stderr


def _snapshots(root: Path) -> list[str]:
    return sorted(p.name for p in (root / "snapshots").iterdir() if not p.name.startswith("."))


def _leftovers(root: Path) -> list[str]:
    """Anything a run builds or discards under a temporary name — none may outlive the run."""
    return sorted(p.name for p in (root / "snapshots").iterdir() if p.name.startswith("."))


def _plant(root: Path, *days: str) -> None:
    """Snapshots as earlier runs would have left them (one file each, nothing to link)."""
    for day in days:
        (root / "snapshots" / day).mkdir(parents=True)
        (root / "snapshots" / day / "planted.txt").write_text(day, encoding="utf-8")


def _days(first: date, last: date) -> list[str]:
    return [(first + timedelta(n)).isoformat() for n in range((last - first).days + 1)]
