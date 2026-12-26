"""`deploy/backup.sh` stops re-copying OLD run directories, and keeps everything else whole."""
from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from backup_builders import SHM, assert_ok, run_backup, share_root
from deploy_state_builders import archive_files, instance_home, run_bundle

#: The stubbed day a snapshot is NAMED after. Unrelated to the age cutoff, which the real clock
#: answers — so the two can never be confused by a reader of this file.
SNAPSHOT_DAY = "2026-10-01"


def _mk_run_id(days_ago: int) -> str:
    """A run id as the engine writes it: `<YYYYMMDD>-<HHMMSS>`, always UTC."""
    stamp = datetime.now(UTC) - timedelta(days=days_ago)
    return f"{stamp:%Y%m%d}-{stamp:%H%M%S}"


#: Each age's run id, computed ONCE at import — the fixture plants these names and the assertions
#: look them up, so the two can never disagree. Computing one per call made a test fail whenever
#: the clock crossed a second between planting and asserting (it did, on the first red-first run).
RUN_IDS = {days: _mk_run_id(days) for days in (30, 8, 2, 0)}


def _run_id(days_ago: int) -> str:
    return RUN_IDS[days_ago]


@pytest.fixture
def home(tmp_path) -> Path:
    """The standard instance, plus one routine with run history at four ages and a full set of the
    things the off-box tier keeps whatever their age."""
    home = instance_home(tmp_path)
    r = home / "routines/aged"
    for days, name in ((30, "old"), (8, "just-old"), (2, "recent"), (0, "today")):
        d = r / "runs" / _run_id(days)
        d.mkdir(parents=True)
        (d / "transcript.jsonl").write_text(f"{name} run\n", encoding="utf-8")
        (d / "sub/1").mkdir(parents=True)
        (d / "sub/1/status.json").write_text("{}", encoding="utf-8")
    # Not a run id: a folder someone left in runs/, which must be carried whatever its mtime.
    (r / "runs/scratch").mkdir(parents=True)
    (r / "runs/scratch/notes.txt").write_text("not a run id", encoding="utf-8")
    for rel, text in (("state/plan.md", "the plan"), (".memory/INDEX.md", "the index"),
                      ("LEDGER.md", "the ledger"), ("audit/report.json", "{}"),
                      ("questions/pending/q.json", "{}"), ("artifacts/out.pdf", "%PDF")):
        (r / rel).parent.mkdir(parents=True, exist_ok=True)
        (r / rel).write_text(text, encoding="utf-8")
    # A conversation is routine-shaped and may hold run folders: carried whole, at any age.
    conv = home / "conversations/c1/runs" / _run_id(30)
    conv.mkdir(parents=True)
    (conv / "transcript.jsonl").write_text("a session he had\n", encoding="utf-8")
    return home


@pytest.fixture
def root(tmp_path) -> Iterator[Path]:
    with share_root(tmp_path) as built:
        yield built


def _copied(root: Path) -> set[str]:
    snap = root / "snapshots" / SNAPSHOT_DAY
    return {str(p.relative_to(snap)) for p in snap.rglob("*") if p.is_symlink() or p.is_file()}


def _run_dirs(copied: set[str], prefix: str = "routines/aged/runs/") -> set[str]:
    return {p[len(prefix):].split("/")[0] for p in copied if p.startswith(prefix)}


@pytest.fixture
def offbox_root(tmp_path) -> Iterator[Path]:
    """An off-box tier root beside the local one, on the same second filesystem the local root
    uses (`share_root`): both tiers refuse a target on the HOME's own device. A FIXTURE, so its
    finalizer removes the directory however the test ends — `/dev/shm` is RAM, and a failing
    test that leaked one left it there for the next boot."""
    if not SHM.is_dir() or not os.access(SHM, os.W_OK) \
            or SHM.stat().st_dev == tmp_path.stat().st_dev:
        pytest.skip("needs a writable filesystem apart from tmp_path for the off-box root")
    base = Path(tempfile.mkdtemp(prefix="rsched-offbox-test-", dir=SHM))
    try:
        yield base / "rsched-backup"
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_a_run_older_than_the_window_is_not_mirrored_off_box_and_a_recent_one_is(home, root,
                                                                                offbox_root):
    """The cut itself, at the default seven days, ON THE TIER THAT HAS THE COST: the 8- and
    30-day runs are absent from the off-box snapshot, the 2-day and today's are whole (their
    `sub/` included — excluding the directory excludes the tree).
    """
    offbox = offbox_root
    proc = run_backup(home, root, SNAPSHOT_DAY, overrides={"MIRROR_ROOT": str(offbox)})
    assert_ok(proc)
    carried = _run_dirs(_copied(offbox))
    assert _run_id(30) not in carried, carried
    assert _run_id(8) not in carried, carried
    assert _run_id(2) in carried, carried
    assert _run_id(0) in carried, carried
    assert f"routines/aged/runs/{_run_id(2)}/sub/1/status.json" in _copied(offbox)
    assert "2 run directories older than 7 days are not" in proc.stdout, proc.stdout


def test_the_local_tier_carries_every_run_whatever_its_age(home, root):
    """The half that loses history if it breaks: the aged-out run is still on the LOCAL disk. Apart
    from the off-box cut, so no change applies the exclusion to both tiers unseen."""
    assert_ok(run_backup(home, root, SNAPSHOT_DAY, overrides={"SKIP_OFFBOX": "1"}))
    carried = _run_dirs(_copied(root))
    assert {_run_id(30), _run_id(8), _run_id(2), _run_id(0)} <= carried, carried
    assert f"routines/aged/runs/{_run_id(30)}/transcript.jsonl" in _copied(root)


def test_everything_his_answer_keeps_is_carried_at_any_age(home, root):
    """`state/`, `.memory/`, `LEDGER`, `audit/` — his words — plus the two things a reader would
    worry about next: a routine's questions/ and artifacts/, and a conversation's own run folder,
    which is a session and not a run transcript."""
    assert_ok(run_backup(home, root, SNAPSHOT_DAY))
    copied = _copied(root)
    for rel in ("routines/aged/state/plan.md", "routines/aged/.memory/INDEX.md",
                "routines/aged/LEDGER.md", "routines/aged/audit/report.json",
                "routines/aged/questions/pending/q.json", "routines/aged/artifacts/out.pdf",
                f"conversations/c1/runs/{_run_id(30)}/transcript.jsonl"):
        assert rel in copied, f"{rel} was dropped; snapshot holds {sorted(copied)}"


def test_a_directory_that_is_not_a_run_id_is_kept(home, root):
    """The direction that loses data if it is wrong: an unparseable name read as "old"."""
    assert_ok(run_backup(home, root, SNAPSHOT_DAY))
    assert "routines/aged/runs/scratch/notes.txt" in _copied(root)


def test_zero_carries_every_run_directory(home, root):
    """So the cut is switchable from the unit file without editing the script."""
    proc = run_backup(home, root, SNAPSHOT_DAY, overrides={"KEEP_RUNS_DAYS": "0"})
    assert_ok(proc)
    carried = _run_dirs(_copied(root))
    assert {_run_id(30), _run_id(8), _run_id(2), _run_id(0)} <= carried, carried
    assert "every run directory is carried" in proc.stdout, proc.stdout


def test_an_offbox_mirror_drops_what_an_earlier_one_had_already_copied(home, root, offbox_root):
    """The off-box mirror converges on the local snapshot MINUS the aged-out runs, even when an
    older off-box snapshot still holds one — `--delete --delete-excluded` is what makes the
    mirror a projection of tonight's local snapshot rather than an accumulation.
    """
    offbox = offbox_root
    stale = offbox / "snapshots/.in-progress/routines/aged/runs" / _run_id(30)
    stale.mkdir(parents=True)
    (stale / "transcript.jsonl").write_text("copied before the cut existed", encoding="utf-8")
    assert_ok(run_backup(home, root, SNAPSHOT_DAY, overrides={"MIRROR_ROOT": str(offbox)}))
    assert _run_id(30) not in _run_dirs(_copied(offbox))


def test_the_migration_tarball_still_carries_every_run(home, tmp_path):
    """The deliberate difference, and the reason the cut is NOT in the shared STATE_EXCLUDES:
    `bundle.sh` writes the one-shot tarball for a host move whose source is decommissioned
    immediately afterwards, so that copy must be complete at every age."""
    out = tmp_path / "bundle.tgz"
    proc = run_bundle(home, out)
    assert proc.returncode == 0, proc.stderr
    tarred = archive_files(out)
    for days in (30, 8, 2, 0):
        rel = f"routines/aged/runs/{_run_id(days)}/transcript.jsonl"
        assert rel in tarred, f"the migration tarball dropped {rel}"
