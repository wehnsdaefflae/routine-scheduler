"""sshfs SHARE MOUNTS — the filesystem half of a bound machine.

A bound machine whose catalog entry sets `share` gets that remote directory mounted at
`<routine>/mnt/<name>/` for the run's lifetime; the routine dir is already a write root, so
local file tools reach the remote files with no extra grant. The engine mounts, unsandboxed,
so the private key never enters a util. A mount is PROVEN live before it is advertised and a
failed one leaves no directory: sshfs daemonizes, so its exit 0 only means the helper forked,
and an empty mountpoint reads exactly like an empty share.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from rsched.config import MachineConfig, RoutineConfig, ServerConfig
from rsched.core.paths import config_file, ensure_gitignored
from rsched.secrets import secrets as secret_store

from .hostkeys import known_hosts_lines

log = logging.getLogger("rsched.machines.mounts")

MOUNT_SUBDIR = "mnt"
#: How long a fresh mount may take to become readable, and how often that is asked.
MOUNT_LIVE_TIMEOUT_S = 10.0
MOUNT_LIVE_POLL_S = 0.25
#: How long one unmount helper may take. Unmounting a FUSE mount whose server is gone can hang
#: with no end, and the engine unmounts in the `finally` that ends every run.
UNMOUNT_TIMEOUT_S = 20
#: A key dir belongs to at most one live run, and a detached run survives a daemon restart:
#: only one older than this at boot is a crash's residue.
MOUNT_KEYDIR_MAX_AGE_S = 48 * 3600


@dataclass
class MountedShare:
    name: str
    mountpoint: Path
    keydir: Path        # the key + known_hosts, where no util can read them; removed on unmount


class _MountError(Exception):
    """A wanted share did not come up; the message is the reason the run is told."""


def routine_mount_dir(routine_dir: Path) -> Path:
    return routine_dir / MOUNT_SUBDIR


def sshfs_argv(mac: MachineConfig, mountpoint: Path, key_path: Path,
               known_hosts_path: Path) -> list[str]:
    """The sshfs command for a machine's share: the pinned host key only, key-only auth, and
    reconnect so a brief drop heals itself.
    """
    port = int(mac.port or 22)
    return [
        "sshfs", f"{mac.user}@{mac.host}:{mac.share}", str(mountpoint),
        "-p", str(port),
        "-o", f"IdentityFile={key_path}",
        "-o", f"UserKnownHostsFile={known_hosts_path}",
        "-o", "StrictHostKeyChecking=yes",
        "-o", "IdentitiesOnly=yes",
        "-o", "reconnect",
        "-o", "ServerAliveInterval=15",
        "-o", "ServerAliveCountMax=3",
        "-o", "BatchMode=yes",           # never prompt (headless)
    ]


# ── liveness ──────────────────────────────────────────────────────────────────────────────

def mount_is_live(mountpoint: Path) -> bool:
    """True only when `mountpoint` is a real mount whose root can actually be READ.

    Two failures both read False: a plain directory (nothing mounted — the silent one) and a
    stale FUSE endpoint, which raises on the listing rather than answering empty.
    """
    try:
        if not mountpoint.is_mount():
            return False
        with os.scandir(mountpoint) as it:
            next(it, None)
    except OSError:
        return False
    return True


def wait_mount_live(mountpoint: Path) -> bool:
    """`mount_is_live`, polled — a just-forked sshfs needs a moment before its root reads."""
    deadline = time.monotonic() + MOUNT_LIVE_TIMEOUT_S
    while True:
        if mount_is_live(mountpoint):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(MOUNT_LIVE_POLL_S)


def _remove_lookalike_mountpoint(mountpoint: Path) -> None:
    """Delete the mountpoint DIRECTORY when nothing is mounted on it, so a read fails on a
    missing path and a write cannot silently land on local disk. Only ever an EMPTY dir
    (`rmdir`): clearing a lookalike must never become deleting data.
    """
    try:
        if not mountpoint.is_mount():
            mountpoint.rmdir()
    except OSError:
        pass


# ── mounting and unmounting ───────────────────────────────────────────────────────────────

def _unmount_path(mountpoint: Path) -> None:
    """Best-effort unmount by whichever helper the host has, each bounded by
    UNMOUNT_TIMEOUT_S; one that hangs is given up on for the next.
    """
    for argv in (["fusermount3", "-u", str(mountpoint)], ["fusermount", "-u", str(mountpoint)],
                 ["umount", str(mountpoint)]):
        if shutil.which(argv[0]):
            try:
                r = subprocess.run(argv, capture_output=True, text=True, check=False,
                                   timeout=UNMOUNT_TIMEOUT_S)
            except subprocess.TimeoutExpired:
                log.warning("unmount %s: %s gave no answer within %ss", mountpoint, argv[0],
                            UNMOUNT_TIMEOUT_S)
                continue
            if r.returncode == 0:
                return


def _mount_base() -> Path:
    """The daemon-private home of the transient key dirs — under the config dir, which the
    util sandbox keeps invisible, unlike /tmp or ~/.cache.
    """
    base = config_file().parent / ".mounts"
    base.mkdir(parents=True, exist_ok=True)
    base.chmod(0o700)
    return base


def _mount_share(name: str, mac: MachineConfig, pem: str, mountpoint: Path,
                 base: Path) -> MountedShare:
    """Mount one share and prove it live, or raise `_MountError` having left nothing behind:
    no half-up FUSE endpoint, no empty directory where the share was promised, no key.
    """
    keydir: Path | None = None
    try:
        _unmount_path(mountpoint)            # clear a stale mount from a crashed prior run
        mountpoint.mkdir(parents=True, exist_ok=True)
        keydir = Path(tempfile.mkdtemp(dir=base))
        key_path, known_hosts_path = keydir / "key", keydir / "known_hosts"
        key_path.write_text(pem if pem.endswith("\n") else pem + "\n", encoding="utf-8")
        key_path.chmod(0o600)
        known_hosts_path.write_text(
            "\n".join(known_hosts_lines(mac.host, mac.port, mac.host_key)) + "\n",
            encoding="utf-8")
        r = subprocess.run(sshfs_argv(mac, mountpoint, key_path, known_hosts_path),
                           capture_output=True, text=True, timeout=45, check=False)
        if r.returncode != 0:
            reason = f"sshfs failed: {r.stderr.strip() or f'exit {r.returncode}'}"
        elif not wait_mount_live(mountpoint):
            reason = (f"sshfs reported success but {MOUNT_SUBDIR}/{name}/ never became "
                      "a readable mount")
        else:
            return MountedShare(name=name, mountpoint=mountpoint, keydir=keydir)
    except (OSError, subprocess.SubprocessError) as exc:
        reason = str(exc)
    _unmount_path(mountpoint)
    _remove_lookalike_mountpoint(mountpoint)
    if keydir is not None:
        shutil.rmtree(keydir, ignore_errors=True)
    raise _MountError(reason)


def mount_routine_shares(
        routine: RoutineConfig, server: ServerConfig, *,
        secrets: dict[str, str] | None = None) -> tuple[list[MountedShare], dict[str, str]]:
    """Mount every bound machine's `share` at `<routine>/mnt/<name>/` for this run.

    Returns `(mounted, unavailable)`: the shares that came up LIVE (hand them to
    `unmount_routine_shares` in a `finally`) and `{name: reason}` for every share that was
    wanted and did not. Never fatal: the run proceeds without a share that is missing its
    key, its pinned host key or its host — and is told so. `secrets` defaults to the central
    store.
    """
    catalog = server.machines or {}
    wanted = [(n, catalog[n]) for n in dict.fromkeys(routine.machines or [])
              if n in catalog and catalog[n].share]
    if not wanted:
        return [], {}
    # Before any mount attempt: a crashed prior run's stale mount must never be swept into
    # the autocommit, which would commit the REMOTE filesystem into the routine's repo.
    ensure_gitignored(routine.dir, MOUNT_SUBDIR, "remote-machine share mounts (transient)")
    if not shutil.which("sshfs"):
        log.warning("machines: sshfs not installed — cannot mount share(s) %s",
                    [n for n, _ in wanted])
        return [], {n: "sshfs is not installed on the host" for n, _ in wanted}
    if secrets is None:
        secrets = secret_store.load_secrets()
    base = _mount_base()
    mounted: list[MountedShare] = []
    unavailable: dict[str, str] = {}
    for name, mac in wanted:
        pem = (secrets.get(mac.key_var) or "").strip() if mac.key_var else ""
        try:
            if not pem or not mac.host_key.strip():
                raise _MountError("no private key" if not pem else "no pinned host key")
            share = _mount_share(name, mac, pem, routine_mount_dir(routine.dir) / name, base)
        except _MountError as why:
            log.warning("machines: cannot mount %r — %s", name, why)
            unavailable[name] = str(why)
            continue
        mounted.append(share)
        log.info("machines: mounted %r share at %s", name, share.mountpoint)
    return mounted, unavailable


def unmount_routine_shares(mounted: list[MountedShare]) -> None:
    """Unmount what `mount_routine_shares` set up and remove the key dirs. Best-effort: a
    killed engine leaves a stale mount, which the next run's mount clears first.
    """
    for m in mounted:
        _unmount_path(m.mountpoint)
        shutil.rmtree(m.keydir, ignore_errors=True)


def sweep_stale_mount_keys() -> int:
    """Remove the key dirs crashed runs abandoned (a clean exit removes its own); returns how
    many. Never raises: it runs on the daemon's boot path, before any per-tick guard exists.
    """
    base = config_file().parent / ".mounts"
    if not base.is_dir():
        return 0
    cutoff = time.time() - MOUNT_KEYDIR_MAX_AGE_S
    removed = 0
    try:
        entries = list(base.iterdir())
    except OSError as exc:
        log.warning("machines: cannot sweep .mounts/ (%s) — skipped", exc)
        return 0
    for d in entries:
        try:
            if d.is_dir() and d.stat().st_mtime < cutoff:
                shutil.rmtree(d, ignore_errors=True)
                removed += 1
        except OSError:
            continue
    if removed:
        log.warning("machines: swept %d stale mount key dir(s) from .mounts/", removed)
    return removed
