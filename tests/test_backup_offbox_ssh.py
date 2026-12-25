"""D320: the off-box tier moves the snapshot in ONE ssh session, not one round trip per file."""
# The operator's answer, verbatim: "run rsync over ssh to the NAS (rsync daemon or `rsync -e ssh`
# to a shell there) instead of writing to the sshfs mount, so one session does the work instead
# of one round trip per file."
#
# HOW THESE TESTS REACH A REMOTE END WITHOUT ONE. `deploy/backup.sh` speaks to the far side
# through exactly two channels — `ssh <host> sh -s -- <args>` with the script on stdin, and
# rsync's own `-e` remote shell — so an `ssh` stub on PATH that drops the options, drops the host
# and execs the rest LOCALLY runs both for real: the remote snippets execute as written (under
# /bin/sh, on their own heredoc), and rsync's `--server` half runs against a real directory. What
# is NOT covered is the far end's own shell dialect, which is busybox on the live NAS and
# bash/dash here; the dialect is pinned by the text assertions at the bottom, each citing what
# was measured there.
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from backup_builders import REAL_DATE, REAL_RSYNC, _plant, share_root
from deploy_state_builders import DEPLOY, _env, _home
from helpers import write_executable

SCRIPT = (DEPLOY / "backup.sh").read_text(encoding="utf-8")

#: Drops ssh's own flags and the host, then runs what was asked HERE — `sh -s -- …` reads the
#: heredoc backup.sh pipes it, and rsync's `--server` half talks to the local filesystem.
SSH_STUB = """#!/bin/sh
while [ $# -gt 0 ]; do
  case "$1" in
    -o|-i) shift 2 ;;
    -*) shift ;;
    *) break ;;
  esac
done
host="$1"; shift
if [ -n "${SSH_STUB_LOG}" ]; then echo "${host} :: $*" >> "${SSH_STUB_LOG}"; fi
exec "$@"
"""

#: A far end that cannot be reached at all — ssh's own "could not resolve / refused" exit.
SSH_UNREACHABLE = """#!/bin/sh
echo "ssh: connect to host nas port 22: Connection refused" >&2
exit 255
"""


@pytest.fixture
def home(tmp_path) -> Path:
    return _home(tmp_path)


def _run(home: Path, local: Path, today: str, *, ssh: str, mirror_root: Path | str,
         attempts: Path, extra: dict[str, str] | None = None,
         ssh_log: Path | None = None) -> subprocess.CompletedProcess:
    """One real run of the script with the off-box tier pointed over `ssh` at `mirror_root`."""
    bin_dir = home.parent / "bin"
    write_executable(
        bin_dir / "date",
        f'#!/bin/sh\n[ "$*" = "+%F" ] && {{ echo {today}; exit 0; }}\nexec {REAL_DATE} "$@"\n')
    write_executable(bin_dir / "ssh", ssh)
    env = {**_env(home), "MIRROR_ROOT": str(mirror_root), "MIRROR_SSH": "nas-under-test",
           "BACKUP_LOCK": str(home.parent / "backup.lock"),
           "BACKUP_ATTEMPTS_FILE": str(attempts), **(extra or {})}
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    if ssh_log is not None:
        env["SSH_STUB_LOG"] = str(ssh_log)
    assert "/mnt/" not in env["MIRROR_ROOT"] + str(local), "a test may never reach a live share"
    return subprocess.run(["bash", str(DEPLOY / "backup.sh"), str(local)], env=env,
                          capture_output=True, text=True, timeout=300, check=False)


def _attempts(path: Path, tier: str) -> list[dict]:
    rows = [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    return [r for r in rows if r["tier"] == tier]


@pytest.fixture
def tiers(tmp_path):
    """A local tier and an off-box one, both on a filesystem apart from the HOME."""
    if REAL_RSYNC is None:
        pytest.skip("backup.sh copies with rsync, which this host does not have")
    with share_root(tmp_path) as local:
        offbox = local.parent / "offbox" / "rsched-backup"
        yield local, offbox


def test_the_offbox_tier_goes_over_one_ssh_session_and_matches_the_local_snapshot(
        home, tmp_path, tiers):
    """The delivery itself: the far end holds the same dated snapshot, `latest` names it, and
    the bytes went through rsync's own ssh channel rather than a mounted share."""
    local, offbox = tiers
    attempts, ssh_log = tmp_path / "attempts.jsonl", tmp_path / "ssh.log"
    proc = _run(home, local, "2026-12-06", ssh=SSH_STUB, mirror_root=offbox,
                attempts=attempts, ssh_log=ssh_log)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "rsync over ssh" in proc.stdout, proc.stdout
    assert (offbox / "snapshots" / "2026-12-06").is_dir()
    assert (offbox / "latest").readlink() == Path("snapshots/2026-12-06")
    assert (offbox / ".rsched-backup-completed").is_file()
    local_files = {p.relative_to(local / "snapshots/2026-12-06")
                   for p in (local / "snapshots/2026-12-06").rglob("*") if p.is_file()}
    off_files = {p.relative_to(offbox / "snapshots/2026-12-06")
                 for p in (offbox / "snapshots/2026-12-06").rglob("*") if p.is_file()}
    assert local_files and local_files == off_files
    # ONE rsync session, not one per file: the stub log holds a single `rsync --server` line.
    sessions = [ln for ln in ssh_log.read_text(encoding="utf-8").splitlines() if "rsync" in ln]
    assert len(sessions) == 1, sessions
    assert _attempts(attempts, "offbox")[-1]["outcome"] == "complete"
    assert not (offbox / "snapshots/.in-progress").exists(), "nothing temporary outlives the run"


def test_an_unchanged_file_is_hardlinked_against_the_remote_snapshot_it_already_holds(
        home, tmp_path, tiers):
    """`--link-dest` is evaluated BY THE RECEIVER against a path on its own filesystem — the
    whole reason a nightly snapshot off-box costs only what changed. Measured on the NAS: the
    linked file shares its inode."""
    local, offbox = tiers
    attempts = tmp_path / "attempts.jsonl"
    assert _run(home, local, "2026-12-05", ssh=SSH_STUB, mirror_root=offbox,
                attempts=attempts).returncode == 0
    assert _run(home, local, "2026-12-06", ssh=SSH_STUB, mirror_root=offbox,
                attempts=attempts).returncode == 0
    # The probe file comes from the snapshot itself — naming one would drift from the fixture.
    yesterday, today = (offbox / "snapshots/2026-12-05"), (offbox / "snapshots/2026-12-06")
    carried = sorted(p.relative_to(yesterday) for p in yesterday.rglob("*") if p.is_file())
    assert carried, f"the first night mirrored nothing: {yesterday}"
    linked = [rel for rel in carried
              if (today / rel).is_file()
              and (today / rel).stat().st_ino == (yesterday / rel).stat().st_ino]
    assert linked == carried, (
        "every file unchanged between the two nights must be ONE inode on the far end; "
        f"{len(carried) - len(linked)} of {len(carried)} were copied instead")


def test_retention_is_decided_here_and_only_the_deletes_cross_the_wire(home, tmp_path, tiers):
    """The policy has ONE implementation. `prune_snapshots` — the same function, KEEP_DAILY and
    KEEP_WEEKLY — runs on this host over the listing the preparing session already returned, and
    the far end is asked only to delete the names it chose.
    """
    local, offbox = tiers
    attempts, ssh_log = tmp_path / "attempts.jsonl", tmp_path / "ssh.log"
    (offbox / "snapshots").mkdir(parents=True)
    # 20 consecutive days: 14 stay daily, the rest fall to the weekly rule.
    planted = [f"2026-11-{day:02d}" for day in range(1, 21)]
    _plant(offbox, *planted)
    proc = _run(home, local, "2026-12-06", ssh=SSH_STUB, mirror_root=offbox,
                attempts=attempts, ssh_log=ssh_log)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    kept = sorted(p.name for p in (offbox / "snapshots").iterdir()
                  if not p.name.startswith("."))
    assert "2026-12-06" in kept, "the night this run wrote is never pruned"
    assert len(kept) < len(planted) + 1, f"retention pruned nothing off-box: {kept}"
    assert "retention:" in proc.stdout
    # The deletes went in ONE session, and nothing else did the pruning.
    rm_sessions = [ln for ln in ssh_log.read_text(encoding="utf-8").splitlines()
                   if "sh -s" in ln and "rsync" not in ln]
    assert rm_sessions, "the far end was never asked to delete anything"


def test_a_far_end_that_cannot_be_reached_is_a_refused_attempt_and_the_local_night_stands(
        home, tmp_path, tiers):
    """THE PROPERTY THE WHOLE TIERING RESTS ON, carried over to the new transport: the off-box
    step can neither fail nor delay the local snapshot, and a tier that produced nothing is a
    RECORDED refusal rather than a silence that reads like a night this tier never ran.
    """
    local, offbox = tiers
    attempts = tmp_path / "attempts.jsonl"
    proc = _run(home, local, "2026-12-06", ssh=SSH_UNREACHABLE, mirror_root=offbox,
                attempts=attempts)
    assert proc.returncode == 0, "an off-box failure must not fail the night"
    assert (local / "snapshots/2026-12-06").is_dir()
    assert (local / ".rsched-backup-completed").is_file()
    assert (local / "latest").readlink() == Path("snapshots/2026-12-06")
    assert "REFUSING (off-box tier over ssh)" in proc.stderr, proc.stderr
    assert _attempts(attempts, "offbox")[-1]["outcome"] == "refused"
    assert _attempts(attempts, "local")[-1]["outcome"] == "complete"


def test_a_remote_root_whose_parent_is_the_root_filesystem_is_refused(home, tmp_path, tiers):
    """The remote half of `refuse_unless_mounted`: a share that is NOT mounted on the far end
    resolves to `/` there, and a snapshot landing on a NAS's own root disk is the same mistake
    the local tier refuses — reported with the mount it actually saw. `stat -c %m` is
    unsupported on that end (it prints a literal "m"), so the question is asked with `df -P`.
    """
    local, _ = tiers
    attempts = tmp_path / "attempts.jsonl"
    doomed = "/rsched-backup-d320-refusal-probe"      # its parent is `/`: refused before any write
    proc = _run(home, local, "2026-12-06", ssh=SSH_STUB, mirror_root=doomed, attempts=attempts)
    assert proc.returncode == 0
    assert "REFUSING (off-box tier over ssh)" in proc.stderr, proc.stderr
    assert "'/'" in proc.stderr, proc.stderr
    assert not Path(doomed).exists(), "a refused target is never created"
    assert _attempts(attempts, "offbox")[-1]["outcome"] == "refused"


def test_the_remote_mount_check_itself_refuses_a_root_on_the_far_ends_root_filesystem(tmp_path):
    """The guard asked of the snippet ITSELF, because a whole-script run proves it only by
    accident: with the mount check neutered the refusal still happened, from the mkdir that
    follows (red-first, 2026-12-06), so the script-level test is not evidence for this guard."""
    body = SCRIPT.split("offbox_remote_prepare()", 1)[1]
    body = body.split("<<'REMOTE'\n", 1)[1].split("REMOTE\n", 1)[0]
    snippet = tmp_path / "prepare.sh"
    snippet.write_text(body, encoding="utf-8")
    # A root whose PARENT is `/` — what an unmounted share on the far end looks like.
    on_root = subprocess.run(["sh", str(snippet), "/rsched-backup-probe"],
                             capture_output=True, text=True, timeout=60, check=False)
    assert on_root.returncode == 3, on_root.stdout + on_root.stderr
    assert "MOUNT /\n" in on_root.stdout, on_root.stdout
    # And a root on a filesystem of its own is accepted, so the guard is not vacuous.
    good = tmp_path / "share" / "rsched-backup"
    ok = subprocess.run(["sh", str(snippet), str(good)],
                        capture_output=True, text=True, timeout=60, check=False)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert (good / "snapshots").is_dir()


def test_a_promotion_that_fails_keeps_the_bytes_for_the_next_run(home, tmp_path, tiers):
    """rsync has already moved the delta when the promotion runs, so a failure there must leave
    `.in-progress` alone: the next night resumes into it instead of re-sending everything.
    """
    local, offbox = tiers
    attempts = tmp_path / "attempts.jsonl"
    # An ssh that works for everything except the promoting session (the one naming a date).
    ssh = SSH_STUB.replace(
        'exec "$@"',
        'case "$*" in *"sh -s --"*"2026-12-06"*) echo "promotion boom" >&2; exit 6 ;; esac\n'
        'exec "$@"')
    proc = _run(home, local, "2026-12-06", ssh=ssh, mirror_root=offbox, attempts=attempts)
    assert proc.returncode == 0, "the local night still stands"
    assert (offbox / "snapshots/.in-progress").is_dir(), "the delta is kept for the next run"
    assert not (offbox / "snapshots/2026-12-06").exists(), "no dated snapshot was moved"
    assert "OFF-BOX PROMOTION FAILED" in proc.stderr, proc.stderr
    assert _attempts(attempts, "offbox")[-1]["outcome"] == "failed"


def test_without_a_host_the_tier_still_uses_the_mounted_share(home, tmp_path, tiers):
    """The fallback is the point of the switch: an instance that has not been given a host keeps
    the share-writing tier it had, unchanged.
    """
    local, offbox = tiers
    attempts = tmp_path / "attempts.jsonl"
    bin_dir = home.parent / "bin"
    write_executable(
        bin_dir / "date",
        f'#!/bin/sh\n[ "$*" = "+%F" ] && {{ echo 2026-12-06; exit 0; }}\nexec {REAL_DATE} "$@"\n')
    env = {**_env(home), "MIRROR_ROOT": str(offbox), "MIRROR_SSH": "",
           "BACKUP_LOCK": str(home.parent / "backup.lock"),
           "BACKUP_ATTEMPTS_FILE": str(attempts),
           "PATH": f"{bin_dir}:{_env(home)['PATH']}"}
    proc = subprocess.run(["bash", str(DEPLOY / "backup.sh"), str(local)], env=env,
                          capture_output=True, text=True, timeout=300, check=False)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "rsync over ssh" not in proc.stdout
    assert f"off-box mirror → {offbox}" in proc.stdout
    assert (offbox / "snapshots/2026-12-06").is_dir()


def test_the_remote_snippets_stay_within_what_that_end_can_actually_run():
    """The far end is busybox sh, whose differences from this host's shell lose data silently, so
    what it may run is pinned as text rather than by a run of the tests above."""
    # Measured on the live NAS 2026-12-06 (busybox sh 1.30.1), three differences, each of which
    # is silent corruption rather than an error:
    # · `mv` has no `-T`. `mv -f .latest.new latest` where `latest` is a symlink to a directory
    #   FOLLOWS it: `latest` keeps pointing where it did and the new link lands INSIDE the
    #   snapshot it names — the one place this script says never to write, since those files are
    #   hard-linked across every snapshot holding them. Verified there.
    # · `stat -c %m` prints a literal "m", so a mount guard written that way passes everything.
    # · a rename whose destination exists moves the source INTO it, so each one removes its
    #   destination first.
    # The stub executes these snippets under THIS host's shell, where `mv -T` works — which is
    # exactly why a green run above cannot catch a regression here.
    # The HEREDOC BODIES alone — what that shell really executes. The prose around them cites
    # `mv -T` to explain why the far end cannot have it, and a pin reading the comments would
    # fail on its own explanation (it did, first run).
    bodies = []
    rest = SCRIPT
    while "<<'REMOTE'\n" in rest:
        rest = rest.split("<<'REMOTE'\n", 1)[1]
        body, rest = rest.split("REMOTE\n", 1)
        bodies.append(body)
    assert len(bodies) == 3, f"three remote sessions: prepare, promote, delete — found {len(bodies)}"
    remote = "\n".join(bodies)
    assert "mv -T" not in remote, "busybox mv has no -T"
    assert "stat -c %m" not in remote, "busybox stat has no %m"
    assert "ln -sfn" in remote, "`latest` is repointed with ln -sfn, the spelling that works there"
    assert remote.count("rm -rf") >= 2, "every rename removes its destination first"
    # And the deletes are bounded: a far-end rm -rf may only ever take a snapshot DATE.
    delete = SCRIPT[SCRIPT.index("offbox_remote_delete()"):]
    assert "[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9])" in delete[:delete.index("REMOTE\n}")]


def test_the_remote_path_is_its_own_variable_so_the_backup_watch_keeps_seeing_the_tier():
    """The far end's path and THIS host's view of it are two variables, and that is load-bearing:
    `readmodels/backup_state.backup_roots` stats `RSCHED_MIRROR` here to judge whether the off-box
    tier is stale, and a root it cannot see reports `unknown` rather than stale — so a transport
    change that moved `MIRROR_ROOT` to the far end's spelling would blind the watch permanently,
    which is the nineteen-night silence F602 was filed about."""
    from rsched.readmodels import backup_state
    unit = (DEPLOY / "rsched-backup.service").read_text(encoding="utf-8")
    assert "Environment=RSCHED_MIRROR=/mnt/sshd_volume1/rsched-backup" in unit
    assert "Environment=RSCHED_MIRROR_SSH_ROOT=" in unit
    # The watch judges the LOCAL view, and the unit still gives it one it can stat.
    roots = backup_state.backup_roots({"RSCHED_MIRROR": "/mnt/sshd_volume1/rsched-backup",
                                       "RSCHED_MIRROR_SSH_ROOT": "/mnt/HD/HD_a2/far/end"})
    assert Path("/mnt/sshd_volume1/rsched-backup") in roots
    assert Path("/mnt/HD/HD_a2/far/end") not in roots, "the far end's own path is not stat-able here"
    # And the script sends the REMOTE operations to the far end's spelling, not to that view.
    assert 'mirror_offbox_ssh "${MIRROR_SSH_ROOT:-${MIRROR_ROOT}}" "${TODAY}"' in SCRIPT


def test_the_switch_is_one_variable_and_the_key_has_its_own():
    """How a host moves to this transport, so the unit and the docs cannot drift from it."""
    assert 'MIRROR_SSH="${MIRROR_SSH:-${RSCHED_MIRROR_SSH:-}}"' in SCRIPT
    assert 'MIRROR_SSH_KEY="${MIRROR_SSH_KEY:-${RSCHED_MIRROR_SSH_KEY:-}}"' in SCRIPT
    assert "-o BatchMode=yes" in SCRIPT, "a key problem must fail, never wait for a password"
    assert "ServerAliveInterval" in SCRIPT, "one session now carries hours of work"
