"""A bound machine's share is mounted for the length of one run: only a mount that can really be read
counts, a share that is not there leaves no directory that looks like an empty one, and neither the mount
nor its private key outlives the run."""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from helpers import server_for
from rsched.config import MachineConfig
from rsched.core.paths import ensure_gitignored
from rsched.engine.loop import runtime
from rsched.engine.loop.runtime import run_routine
from rsched.machines import mounts
from scripted_endpoint import finish, write_file


def _mac(name, **kw):
    m = MachineConfig(host=kw.pop("host", "10.0.0.9"), user=kw.pop("user", "rs"), **kw)
    m.name = name
    return m


def test_sshfs_argv_shape():
    mac = _mac("gpu", port=2222, share="/srv/data")
    argv = mounts.sshfs_argv(mac, Path("/r/mnt/gpu"), Path("/k/key"), Path("/k/known"))
    assert argv[0] == "sshfs"
    assert f"{mac.user}@{mac.host}:/srv/data" in argv and "/r/mnt/gpu" in argv
    assert "-p" in argv and "2222" in argv and "StrictHostKeyChecking=yes" in argv
    assert any(a.startswith("IdentityFile=") for a in argv)
    assert any(a.startswith("UserKnownHostsFile=") for a in argv)


def test_routine_mount_dir(tmp_path):
    assert mounts.routine_mount_dir(tmp_path) == tmp_path / "mnt"


def test_a_hung_unmount_is_given_up_on_and_the_next_helper_tried(tmp_path, monkeypatch):
    """The engine unmounts in the `finally` that ends every run, and an unmount of a FUSE mount
    whose server is gone can hang with no end, so each helper runs under a timeout."""
    calls: list[tuple] = []

    def fake_run(argv, **kw):
        calls.append((argv[0], kw.get("timeout")))
        if argv[0] == "fusermount3":
            raise subprocess.TimeoutExpired(argv, kw.get("timeout") or 0)
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(mounts.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(mounts.subprocess, "run", fake_run)
    mounts._unmount_path(tmp_path / "mnt" / "gpu")
    assert [name for name, _t in calls] == ["fusermount3", "fusermount"]
    assert all(t == mounts.UNMOUNT_TIMEOUT_S for _n, t in calls)


def test_ensure_gitignore_idempotent(tmp_path):
    (tmp_path / ".gitignore").write_text("runs/\n", encoding="utf-8")
    ensure_gitignored(tmp_path, mounts.MOUNT_SUBDIR, "remote-machine share mounts")
    gi = (tmp_path / ".gitignore").read_text(encoding="utf-8")
    assert "mnt/" in gi and "runs/" in gi and "# remote-machine share mounts" in gi
    ensure_gitignored(tmp_path, mounts.MOUNT_SUBDIR, "again")     # idempotent
    assert (tmp_path / ".gitignore").read_text(encoding="utf-8").count("mnt/") == 1
    (tmp_path / ".gitignore").write_text(".venv\n", encoding="utf-8")      # no slash: enough
    ensure_gitignored(tmp_path, ".venv", "the scripts venv")
    assert (tmp_path / ".gitignore").read_text(encoding="utf-8") == ".venv\n"


def _share_setup(tmp_path, monkeypatch, *, sshfs=True, run_rc=0, live=True):
    monkeypatch.setattr(mounts.shutil, "which",
                        lambda b: "/usr/bin/sshfs" if (sshfs and b == "sshfs") else None)
    # No real sshfs runs in the suite, so nothing is ever a real mount: steer the liveness
    # probe directly. With `live=False` sshfs exits 0 and the mount never comes up.
    monkeypatch.setattr(mounts, "mount_is_live", lambda mp: live)
    monkeypatch.setattr(mounts, "MOUNT_LIVE_TIMEOUT_S", 0.0)
    monkeypatch.setattr(mounts, "_mount_base", lambda: tmp_path / ".mounts")
    (tmp_path / ".mounts").mkdir(exist_ok=True)
    if run_rc is not None:
        monkeypatch.setattr(mounts.subprocess, "run",
                            lambda *a, **k: SimpleNamespace(returncode=run_rc, stdout="", stderr="x"))
    mac = _mac("gpu", key_var="K", host_key="ssh-ed25519 AAA", share="/srv")
    routine = SimpleNamespace(dir=tmp_path / "routine", machines=["gpu"])
    (tmp_path / "routine").mkdir(exist_ok=True)
    return routine, SimpleNamespace(machines={"gpu": mac})


def test_mount_skips_when_no_share(tmp_path):
    routine = SimpleNamespace(dir=tmp_path, machines=["gpu"])
    server = SimpleNamespace(machines={"gpu": _mac("gpu", key_var="K")})   # no share
    assert mounts.mount_routine_shares(routine, server, secrets={"K": "P"}) == ([], {})


def test_mount_skips_when_sshfs_missing(tmp_path, monkeypatch):
    routine, server = _share_setup(tmp_path, monkeypatch, sshfs=False, run_rc=None)
    mounted, unavailable = mounts.mount_routine_shares(routine, server, secrets={"K": "P"})
    assert mounted == [] and "sshfs" in unavailable["gpu"]


def test_mount_skips_when_key_unset(tmp_path, monkeypatch):
    routine, server = _share_setup(tmp_path, monkeypatch, run_rc=None)
    mounted, unavailable = mounts.mount_routine_shares(routine, server, secrets={})
    assert mounted == [] and unavailable == {"gpu": "no private key"}


def test_mount_nonfatal_on_sshfs_failure(tmp_path, monkeypatch):
    routine, server = _share_setup(tmp_path, monkeypatch, run_rc=1)       # sshfs exits nonzero
    mounted, unavailable = mounts.mount_routine_shares(routine, server, secrets={"K": "PEM"})
    assert mounted == [] and "sshfs failed" in unavailable["gpu"]


def test_mount_success_returns_share_and_scopes_key(tmp_path, monkeypatch):
    """The success path: sshfs exits 0 -> a MountedShare with the routine's mnt/<name>
    mountpoint, the PEM written 0600 into a daemon-private keydir beside a pinned
    known_hosts, and mnt/ gitignored; unmount removes the keydir again."""
    routine, server = _share_setup(tmp_path, monkeypatch, run_rc=0)
    got, unavailable = mounts.mount_routine_shares(routine, server, secrets={"K": "PEM-KEY"})
    assert len(got) == 1 and unavailable == {}
    ms = got[0]
    assert ms.name == "gpu"
    assert ms.mountpoint == tmp_path / "routine" / "mnt" / "gpu"
    key = ms.keydir / "key"
    assert key.read_text(encoding="utf-8") == "PEM-KEY\n"
    assert (key.stat().st_mode & 0o777) == 0o600
    assert "ssh-ed25519 AAA" in (ms.keydir / "known_hosts").read_text(encoding="utf-8")
    assert "mnt/" in (tmp_path / "routine" / ".gitignore").read_text(encoding="utf-8")

    mounts.unmount_routine_shares(got)
    assert not ms.keydir.exists()              # the PEM never outlives the run


# ---- a mount that can be read ----------------------------------------------------------------


def test_mount_is_live_distinguishes_plain_dir_from_mount(tmp_path, monkeypatch):
    """The directory is made before sshfs runs, so a failed mount leaves an empty one that reads
    exactly like an empty share."""
    d = tmp_path / "mp"
    d.mkdir()
    assert mounts.mount_is_live(d) is False              # exists, readable, but not a mount
    monkeypatch.setattr(mounts.Path, "is_mount", lambda self: True)
    assert mounts.mount_is_live(d) is True


def test_mount_is_live_reports_stale_endpoint_as_dead(tmp_path, monkeypatch):
    """A stale FUSE endpoint raises on the listing: it reads as NOT LIVE, never as an empty
    share."""
    d = tmp_path / "mp"
    d.mkdir()
    monkeypatch.setattr(mounts.Path, "is_mount", lambda self: True)

    def boom(_p):
        raise OSError(107, "Transport endpoint is not connected")

    monkeypatch.setattr(mounts.os, "scandir", boom)
    assert mounts.mount_is_live(d) is False


def test_mount_removes_lookalike_dir_when_never_live(tmp_path, monkeypatch):
    """sshfs exits 0 and the mount never comes up. The share is unavailable WITH a reason and no
    empty directory is left, so a read fails on a missing path and a write cannot land on the local
    disk."""
    routine, server = _share_setup(tmp_path, monkeypatch, run_rc=0, live=False)
    mounted, unavailable = mounts.mount_routine_shares(routine, server, secrets={"K": "PEM"})
    assert mounted == []
    assert "never became a readable mount" in unavailable["gpu"]
    assert not (tmp_path / "routine" / "mnt" / "gpu").exists()


def test_remove_lookalike_never_deletes_data(tmp_path):
    """Clearing a lookalike must never become deleting data: a non-empty mountpoint stays."""
    mp = tmp_path / "mp"
    mp.mkdir()
    (mp / "keep.txt").write_text("data", encoding="utf-8")
    mounts._remove_lookalike_mountpoint(mp)
    assert (mp / "keep.txt").read_text(encoding="utf-8") == "data"


# ---- the length of one run -------------------------------------------------------------------

#: Stands in for what `mount_routine_shares` hands back, with the `.name` the run records.
SENTINEL_SHARE = SimpleNamespace(name="gpu")


def test_run_routine_mounts_then_unmounts(make_routine, scripted, monkeypatch):
    calls: list = []
    monkeypatch.setattr(mounts, "mount_routine_shares",
                        lambda routine, server, **k: (calls.append("mount"),
                                                      ([SENTINEL_SHARE], {}))[1])
    monkeypatch.setattr(mounts, "unmount_routine_shares",
                        lambda mounted: calls.append(("unmount", mounted)))
    d = make_routine(slug="mountr")
    scripted([write_file("state/out.txt", content="x"), finish(summary="done")])
    status, _ = run_routine(d, server_for(d, libraries_home=d.parent.parent / "lib"),
                            run_ts="20260708-070000")
    assert status == "ok"
    assert calls[0] == "mount" and calls[-1] == ("unmount", [SENTINEL_SHARE])


def test_run_routine_unmounts_even_when_loop_raises(make_routine, scripted, monkeypatch):
    unmounted: list = []
    monkeypatch.setattr(mounts, "mount_routine_shares",
                        lambda routine, server, **k: ([SENTINEL_SHARE], {}))
    monkeypatch.setattr(mounts, "unmount_routine_shares", unmounted.append)

    class BoomLoop:
        def __init__(self, *a, **k):
            pass

        def run(self):
            raise RuntimeError("boom")

    monkeypatch.setattr(runtime, "EngineLoop", BoomLoop)
    d = make_routine(slug="boomr")
    scripted([])
    with pytest.raises(RuntimeError, match="boom"):
        run_routine(d, server_for(d, libraries_home=d.parent.parent / "lib"),
                    run_ts="20260708-070000")
    assert unmounted == [[SENTINEL_SHARE]]    # the finally ran despite the crash


def test_sweep_survives_unreadable_mounts(tmp_path, monkeypatch):
    """The sweep runs while the daemon boots, before any tick is guarded, so an unreadable mounts
    directory is skipped and said, never raised."""
    base = tmp_path / ".mounts"
    base.mkdir()
    (base / "stale").mkdir()
    monkeypatch.setattr(mounts, "config_file", lambda: tmp_path / "config.yaml")
    base.chmod(0o000)
    try:
        assert mounts.sweep_stale_mount_keys() == 0
    finally:
        base.chmod(0o755)
