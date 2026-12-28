"""What a user sees of the file system: the work done INSIDE one mount namespace.

Runs as a process of its own (`python -m machine.guest.supervisor.namespace`), because a process
with threads may not change its mount namespace. It reads one job as JSON from standard input,
`{"do": name, "space": fd|null, …}`, and answers with one JSON line. With no `space` it makes a new
namespace and then waits for the end of its input, so that the supervisor can take hold of it.

A user has two: one for its commands and one for its screen. Both hold the home disk; only the
first holds the run's folders, so a program on the screen sees those that were shown to it and no
other. The device's own mount stays below `PRIVATE_DIR`, which only root can enter.
"""
from __future__ import annotations

import errno
import json
import os
import shutil
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from . import mounts

PRIVATE_DIR = "/run/private"
TREE = f"{PRIVATE_DIR}/tree"
DOOR = "/run/screen-door.sock"
VNC_DIR = "/run/vnc"
#: The session's own runtime folder. Not `/run/user/<uid>`, which the user's commands see too.
SESSION_DIR = "/run/session"
#: How long a device the hypervisor has just attached may take to appear.
DEVICE_WAIT_S = 10.0
#: How often a mount is looked for that the user keeps moving.
_DETACH_TRIES = 100
#: The user's temporary files live on its own disk, so they fill nobody else's.
SCRATCH = ".machine"

Reply = dict[str, Any]


def _wait_for(path: str) -> None:
    deadline = time.monotonic() + DEVICE_WAIT_S
    while not Path(path).exists():
        if time.monotonic() > deadline:
            raise OSError(errno.ENODEV, f"the disk did not appear within {DEVICE_WAIT_S:g} s", path)
        time.sleep(0.05)


def _give(root: str, uid: int) -> None:
    """Make `uid` the owner of everything in `root`, the root itself last: a run of this that was
    cut short is then seen, and done again.
    """
    for _path, folders, files, at in os.fwalk(root, topdown=False, follow_symlinks=False):
        for name in (*folders, *files):
            os.chown(name, uid, uid, dir_fd=at, follow_symlinks=False)
    os.chown(root, uid, uid)


def _scratch(home: str, name: str, targets: tuple[str, ...]) -> None:
    """Mount an emptied folder of the home disk over each of `targets`. The way to it over the home
    is closed: the commands and the screen see one home, and neither the other's temporary files.
    """
    with mounts.folder(f"{home}/{SCRATCH}", make_for=0) as at:
        os.chown(f"/proc/self/fd/{at}", 0, 0)       # the user may have made it
        Path(f"/proc/self/fd/{at}").chmod(0o700)
        # Its owner can put anything in the folder's place; neither call follows a link.
        try:
            shutil.rmtree(name, dir_fd=at)
        except FileNotFoundError:
            pass
        except OSError:
            os.unlink(name, dir_fd=at)
        with mounts.folder(name, make_for=0, beneath=at) as fresh:
            Path(f"/proc/self/fd/{fresh}").chmod(0o1777)
            for target in targets:
                mounts.bind(fresh, target, make_for=0)


def _own_run(uid: int, sockets: dict[str, str]) -> None:
    """Replace /run by an empty one, which hides the system's own sockets, holding the runtime
    folder of `uid` and the folders and sockets `sockets` names, target to source.
    """
    held = {target: os.open(source, os.O_PATH | os.O_CLOEXEC)
            for target, source in sockets.items()}
    mounts.mount("tmpfs", "/run", "tmpfs", mounts.NOSUID | mounts.NODEV, "mode=755,size=64m")
    Path(PRIVATE_DIR).mkdir(mode=0o700)
    Path("/run/lock").mkdir()
    Path("/run/lock").chmod(0o1777)
    Path("/run/user").mkdir(mode=0o755)
    for target, fd in held.items():
        mounts.bind(fd, target, make_for=uid)
        os.close(fd)


def _home(job: dict[str, Any], scratch: str) -> None:
    """The namespace's common part: the home disk, private temporary folders, private memory."""
    uid, home, disk = int(job["uid"]), str(job["home"]), str(job["disk"])
    _wait_for(disk)
    mounts.propagate(mounts.PRIVATE)
    with mounts.folder(home, make_for=0) as at:
        mounts.mount(disk, f"/proc/self/fd/{at}", "ext4", mounts.NOSUID | mounts.NODEV)
    if Path(home).stat().st_uid != uid:
        _give(home, uid)
    _scratch(home, scratch, ("/tmp", "/var/tmp"))  # noqa: S108 — mount points, not files
    mounts.mount("tmpfs", "/dev/shm", "tmpfs",  # noqa: S108 — likewise
                 mounts.NOSUID | mounts.NODEV, "mode=1777,size=50%")


def open_commands(job: dict[str, Any]) -> Reply:
    """A namespace for the user's commands, with the door at which one of them asks for a folder to
    be shown on the screen.
    """
    uid = int(job["uid"])
    _home(job, "tmp")
    _own_run(uid, {f"/run/user/{uid}": str(job["runtime"]), DOOR: str(job["door"])})
    mounts.propagate(mounts.SHARED)
    return {}


def open_screen(job: dict[str, Any]) -> Reply:
    """A namespace for the user's screen: its own temporary folders, the screens' resolver and the
    folder of its VNC socket. Not the door: its programs have the same uid as the commands, and one
    that a web page took over would ask for every folder of the run.
    """
    uid = int(job["uid"])
    _home(job, "screen-tmp")
    Path("/tmp/.X11-unix").mkdir()  # noqa: S108 — where X keeps its sockets
    Path("/tmp/.X11-unix").chmod(0o1777)  # noqa: S108 — likewise
    _own_run(uid, {f"/run/user/{uid}": str(job["runtime"]), VNC_DIR: str(job["vnc"])})
    Path(SESSION_DIR).mkdir(mode=0o700)
    os.chown(SESSION_DIR, uid, uid)
    with mounts.entry(str(job["resolver"])) as resolver:
        mounts.bind(resolver, "/etc/resolv.conf", make_for=0)
    mounts.propagate(mounts.SHARED)
    return {}


def _attach(tag: str) -> None:
    """Mount the user's folder device below `PRIVATE_DIR`, waiting for it to appear."""
    Path(TREE).mkdir(exist_ok=True)
    deadline = time.monotonic() + DEVICE_WAIT_S
    while True:
        try:
            mounts.mount(tag, TREE, "virtiofs", mounts.NOSUID | mounts.NODEV)
            return
        except OSError as exc:
            if time.monotonic() > deadline:
                raise OSError(exc.errno, f"the folder device {tag} did not mount within "
                                         f"{DEVICE_WAIT_S:g} s: {exc.strerror}") from None
            time.sleep(0.05)


@contextmanager
def _in_tree(path: str) -> Iterator[int]:
    """An fd on the run's `path` in the attached device."""
    with mounts.folder(TREE) as tree:
        try:
            with mounts.entry(path, beneath=tree) as source:
                yield source
        except FileNotFoundError as exc:
            raise OSError(exc.errno, "it is not among the attached folders", path) from None


def _bind_all(job: dict[str, Any]) -> dict[str, int]:
    """Bind each of the job's `paths` at its own place. What lies in the home is made for the
    user; a mount point elsewhere is the system's.
    """
    home = f"{job['home']}/"
    made: dict[str, int] = {}
    try:
        for path in job["paths"]:
            owner = int(job["uid"]) if path.startswith(home) else 0
            with _in_tree(path) as source:
                made[path] = mounts.bind(source, path, make_for=owner)
    except OSError:
        _detach(set(made.values()), set())
        raise
    return made


def _virtiofs() -> list[mounts.Mounted]:
    return [m for m in mounts.table() if m.fstype == "virtiofs"]


def _unmount_all(found: Callable[[], list[mounts.Mounted]]) -> None:
    """Unmount what `found` lists, the last first, and ask it again after each: a folder inside
    another is mounted in the device and at its own place, and leaves both in one step.
    """
    while held := found():
        mounts.unmount(held[-1].path)


def mount_tree(job: dict[str, Any]) -> Reply:
    """Attach the device and bind the user's folders; nothing stays mounted when one fails."""
    _attach(str(job["tag"]))
    try:
        return {"mounts": _bind_all(job)}
    except OSError:
        _unmount_all(_virtiofs)
        raise


def _detach(ids: set[int], paths: set[str]) -> None:
    """Take mounts away while programs may still use them: by id, because the user can rename the
    folder above one, and by path for what lies inside another mount. One that was not where the
    table said has gone with the one above it, or was moved: the table is read again.
    """
    for _ in range(_DETACH_TRIES):
        rows = [held for held in _virtiofs() if held.id in ids or held.path in paths]
        if all(mounts.detach(held) for held in reversed(rows)):
            return
    raise OSError(errno.EBUSY, "the folder above it keeps changing its place", rows[0].path)


def bind_tree(job: dict[str, Any]) -> Reply:
    """Bind more folders of the attached device: all of the job's `paths`, or none."""
    return {"mounts": _bind_all(job)}


def take_away(job: dict[str, Any]) -> Reply:
    """Unmount the mounts `ids` and whatever is mounted at `paths`."""
    _detach(set(job["ids"]), set(job["paths"]))
    return {}


def unmount_tree(_job: dict[str, Any]) -> Reply:
    """Unmount every folder and the device; an error while one is in use, never lazily: a guest
    that is suspended with a folder attached never gets it back.
    """
    _unmount_all(_virtiofs)
    return {}


def show(job: dict[str, Any]) -> Reply:
    """Mount one folder of the run's at `target` in the screen's namespace `into`. It is taken from
    where the commands have it: the device can be attached only once. While a folder inside it is
    in use, the kernel answers a second mount of the device with that folder and not with the root.
    """
    with _in_tree(str(job["path"])) as source, \
            mounts.apart(source, read_only=not job["rw"]) as made:
        os.setns(job["into"], os.CLONE_NEWNS)
        return {"mount": mounts.put(made, str(job["target"]), make_for=int(job["uid"]))}


def hide(job: dict[str, Any]) -> Reply:
    """Take shown folders away from the screen's programs, each with its empty mount point."""
    _detach({int(shown["id"]) for shown in job["shown"]}, set())
    for shown in job["shown"]:
        parent, name = os.path.split(str(shown["target"]))
        try:
            with mounts.folder(parent) as at:
                os.rmdir(name, dir_fd=at)
        except OSError:
            pass            # the user put something there: it is theirs
    return {}


def close(job: dict[str, Any]) -> Reply:
    """Unmount the folders and the home disk, so that both devices can be taken away."""
    _unmount_all(_virtiofs)
    homes = {m.device for m in mounts.table() if m.path == job["home"]}
    _unmount_all(lambda: [m for m in mounts.table() if m.device in homes])
    return {}


JOBS = {job.__name__: job for job in (open_commands, open_screen, mount_tree, bind_tree,
                                      take_away, unmount_tree, show, hide, close)}


def main() -> int:
    job = json.loads(sys.stdin.readline())
    os.umask(0o022)
    try:
        if job["space"] is None:
            os.unshare(os.CLONE_NEWNS)
        else:
            os.setns(job["space"], os.CLONE_NEWNS)
        reply = {"ok": True, **JOBS[job["do"]](job)}
    except OSError as exc:
        where = f" ({exc.filename})" if exc.filename else ""
        reply = {"error": f"{exc.strerror or exc}{where}"}
    sys.stdout.write(json.dumps(reply) + "\n")
    sys.stdout.flush()
    if job["space"] is None:
        sys.stdin.read()
    return 0


if __name__ == "__main__":
    sys.exit(main())
