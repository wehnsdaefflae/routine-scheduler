"""One user's staged tree on the host: a small read-only-to-everyone skeleton with exactly the
user's folders bound into it, which one file daemon then serves to the guest.

Root code. A path is opened component by component through no symbolic link, and the mount calls
take the open descriptors, so nothing a routine does to a folder meanwhile leads a mount elsewhere.
What is read-only is so before it is visible, and holds against the guest's root as well.
"""

from __future__ import annotations

import contextlib
import ctypes
import errno
import os
import stat
from collections.abc import Iterable
from pathlib import Path

from .tree import Entry
from .wire import RefusalError

# linux/mount.h, linux/fcntl.h; the syscall numbers are the same on every architecture.
_SYS_OPEN_TREE = 428
_SYS_MOVE_MOUNT = 429
_SYS_MOUNT_SETATTR = 442
_OPEN_TREE_CLONE = 1
_AT_EMPTY_PATH = 0x1000
_AT_RECURSIVE = 0x8000
_MOVE_FROM_FD = 0x4
_MOVE_TO_FD = 0x40
_ATTR_RDONLY = 0x1
_ATTR_NOSUID = 0x2
_ATTR_NODEV = 0x4
_MS_NOSUID = 2
_MS_NODEV = 4
_MS_PRIVATE = 1 << 18
_MNT_DETACH = 2

_PATH_ONLY = os.O_PATH | os.O_CLOEXEC | os.O_NOFOLLOW


class _MountAttr(ctypes.Structure):
    _fields_ = (("attr_set", ctypes.c_uint64), ("attr_clr", ctypes.c_uint64),
                ("propagation", ctypes.c_uint64), ("userns_fd", ctypes.c_uint64))


def _check(result: int, step: str) -> int:
    if result < 0:
        err = ctypes.get_errno()
        raise OSError(err, f"{step}: {os.strerror(err)}")
    return result


def _libc() -> ctypes.CDLL:
    return ctypes.CDLL(None, use_errno=True)


def _bind(source: int, target: int, *, read_only: bool) -> None:
    """Mount what `source` is open on, with everything mounted beneath it, over `target`. A copy of
    a mount shares its fate with the original until it is made private, so that comes first.
    """
    libc = _libc()
    copy = _check(libc.syscall(_SYS_OPEN_TREE, source, b"",
                               _AT_EMPTY_PATH | _AT_RECURSIVE | _OPEN_TREE_CLONE | os.O_CLOEXEC),
                  "open_tree")
    try:
        attr = _MountAttr(_ATTR_NOSUID | _ATTR_NODEV | (_ATTR_RDONLY if read_only else 0), 0,
                          _MS_PRIVATE, 0)
        _check(libc.syscall(_SYS_MOUNT_SETATTR, copy, b"", _AT_EMPTY_PATH | _AT_RECURSIVE,
                            ctypes.byref(attr), ctypes.sizeof(attr)), "mount_setattr")
        _check(libc.syscall(_SYS_MOVE_MOUNT, copy, b"", target, b"",
                            _MOVE_FROM_FD | _MOVE_TO_FD), "move_mount")
    finally:
        os.close(copy)


def _skeleton(target: str) -> None:
    """An empty directory tree of root's own over `target`: the guest sees it and cannot write."""
    _check(_libc().mount(b"tmpfs", target.encode(), b"tmpfs", _MS_NOSUID | _MS_NODEV,
                         b"mode=0755,size=16m"), "mount tmpfs")


def _detach(target: str) -> None:
    """Take the mount at `target` away with all beneath it; what is still open there stays usable
    to its holder only.
    """
    _check(_libc().umount2(target.encode(), _MNT_DETACH), "umount")


def _by_fd(fd: int) -> str:
    return f"/proc/self/fd/{fd}"


def open_real(path: str) -> int:
    """A descriptor on `path`, which goes through no symbolic link and is none."""
    fd = os.open("/", _PATH_ONLY)
    for part in path.strip("/").split("/"):
        try:
            entry = os.open(part, _PATH_ONLY, dir_fd=fd)
        finally:
            os.close(fd)
        fd = entry
        if stat.S_ISLNK(os.fstat(fd).st_mode):
            os.close(fd)
            raise RefusalError("refused", f"{path} is or goes through a symbolic link")
    return fd


class Judge:
    """Which host paths may be staged at all, asked by the root helper whatever the caller said."""

    def __init__(self, share_roots: Iterable[Path], run_homes: Iterable[Path],
                 read_only: Iterable[Path] = (), withheld: Iterable[Path] = ()) -> None:
        self.share_roots = tuple(share_roots)
        self.run_homes = tuple(run_homes)
        self.read_only = tuple(read_only)
        #: The broker's own directories, its key and every home disk among them.
        self.withheld = tuple(withheld)

    def check(self, entry: Entry) -> None:
        """Refuse, by name, a path outside the mirrored folders and a writable one that would hand
        out a routine's own settings.
        """
        path = Path(entry.path)
        if not any(path.is_relative_to(root) for root in (*self.share_roots, *self.read_only)):
            raise RefusalError(
                "refused", f"{path} is not in the machine's reach: its container mirrors only "
                           f"{', '.join(map(str, self.share_roots))}")
        if any(path.is_relative_to(own) or (entry.mode != "list" and own.is_relative_to(path))
               for own in self.withheld):
            raise RefusalError("refused", f"{path} is or holds the machine's own files, which no "
                                          "user of it may see")
        if entry.mode != "rw":
            return
        if any(path.is_relative_to(own) for own in self.read_only):
            raise RefusalError("refused", f"{path} is the scheduler's own and never writable")
        holds_root = (path.name == "routine.yaml" or path.parent in self.run_homes
                      or any(home.is_relative_to(path) for home in self.run_homes)
                      or os.path.lexists(path / "routine.yaml"))
        if holds_root:
            raise RefusalError("refused", f"{path} holds a routine's own root or settings, which "
                                          "are never writable; name the entries beneath it")


class Stage:
    """The staged tree of one user. Not thread-safe: the helper serves one request per user at a
    time.
    """

    def __init__(self, root: Path, judge: Judge) -> None:
        self.root = root
        self._judge = judge
        #: Each entry that is there, and whether it is a mount or a directory of the skeleton.
        self._mounted: dict[str, bool] = {}
        #: The skeleton's own filesystems, by the entry that made them ("" for the root).
        self._skeletons: dict[str, int] = {}

    def bind(self, entries: Iterable[Entry]) -> list[str]:
        """Add `entries`, topmost first; the optional ones that do not exist are returned. All are
        judged before the first is mounted, and one that fails takes the others back with it.
        """
        entries = list(entries)
        for entry in entries:
            self._judge.check(entry)
        if not self._skeletons:
            self.root.mkdir(mode=0o755, parents=True, exist_ok=True)
            _skeleton(str(self.root))
            self._skeletons[""] = self.root.stat().st_dev
        skipped: list[str] = []
        added: list[str] = []
        try:
            for entry in entries:
                (added if self._add(entry) else skipped).append(entry.path)
        except BaseException:
            self.unbind(reversed(added))
            raise
        return skipped

    def _add(self, entry: Entry) -> bool:
        try:
            source = open_real(entry.path)
        except OSError as exc:
            if entry.optional and isinstance(exc, FileNotFoundError):
                return False
            raise RefusalError("refused", f"{entry.path} cannot be shared with the machine: "
                                          f"{exc.strerror}") from None
        try:
            mode = os.fstat(source).st_mode
            if not (stat.S_ISDIR(mode) or (stat.S_ISREG(mode) and entry.mode != "list")):
                raise RefusalError("refused", f"{entry.path} is not a folder"
                                   + ("" if entry.mode == "list" else " or a plain file"))
            target = self._target(entry.path, directory=stat.S_ISDIR(mode))
            try:
                self._mounted[entry.path] = self._put(entry, source, target)
            finally:
                os.close(target)
        finally:
            os.close(source)
        return True

    def _put(self, entry: Entry, source: int, target: int) -> bool:
        """Show the entry at `target`; whether that took a mount."""
        if entry.mode != "list":
            _bind(source, target, read_only=entry.mode == "ro")
            return True
        if self._is_skeleton(target):
            return False
        _skeleton(_by_fd(target))
        fd = self._walk(entry.path)
        self._skeletons[entry.path] = os.fstat(fd).st_dev
        os.close(fd)
        return True

    def _is_skeleton(self, fd: int) -> bool:
        return os.fstat(fd).st_dev in self._skeletons.values()

    def _walk(self, path: str, *, create: bool = False, directory: bool = True) -> int:
        """A descriptor on `path` inside the stage. `create` makes what is missing, only where the
        skeleton is: elsewhere it would appear in the operator's own folder.
        """
        parts = path.strip("/").split("/")
        fd = os.open(self.root, _PATH_ONLY | os.O_DIRECTORY)
        for i, part in enumerate(parts):
            try:
                try:
                    entry = os.open(part, _PATH_ONLY, dir_fd=fd)
                except FileNotFoundError:
                    if not create or not self._is_skeleton(fd):
                        raise
                    if directory or i < len(parts) - 1:
                        os.mkdir(part, 0o755, dir_fd=fd)
                    else:
                        os.close(os.open(part, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644,
                                         dir_fd=fd))
                    entry = os.open(part, _PATH_ONLY, dir_fd=fd)
            finally:
                os.close(fd)
            fd = entry
            if stat.S_ISLNK(os.fstat(fd).st_mode):
                os.close(fd)
                raise RefusalError("refused", f"{path} was replaced by a symbolic link")
        return fd

    def _target(self, path: str, *, directory: bool) -> int:
        try:
            return self._walk(path, create=True, directory=directory)
        except OSError as exc:
            raise RefusalError("refused", f"{path} cannot be placed in the folder above it: "
                                          f"{exc.strerror}") from None

    def unbind(self, paths: Iterable[str]) -> None:
        """Take `paths` away, deepest first; one that is not there is no error."""
        for path in paths:
            if path not in self._mounted:
                continue
            if self._mounted[path]:
                self._unmount(path)
            self._skeletons.pop(path, None)     # the number is given out again
            del self._mounted[path]
            self._clear(path)

    def _find(self, path: str) -> int | None:
        """A descriptor on `path` inside the stage, None when nothing of that name is left."""
        try:
            return self._walk(path)
        except (FileNotFoundError, NotADirectoryError, RefusalError):
            return None

    def _unmount(self, path: str) -> None:
        """Detach the mount at `path`. Inside a folder shown whole, the kernel has done so already
        when somebody on the host deleted or replaced what it was mounted on.
        """
        if (fd := self._find(path)) is None:
            return
        try:
            _detach(_by_fd(fd))
        except OSError as exc:
            if exc.errno != errno.EINVAL:       # EINVAL: nothing is mounted there
                raise
        finally:
            os.close(fd)

    def _clear(self, path: str) -> None:
        """Remove the mount point the skeleton held for `path`, so the name is gone with it. One
        that still holds other entries stays.
        """
        parent, name = os.path.split(path)
        fd = self._find(parent) if parent != "/" else os.open(self.root, _PATH_ONLY)
        if fd is None:
            return
        try:
            if not self._is_skeleton(fd):
                return
            if stat.S_ISDIR(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode):
                with contextlib.suppress(OSError):
                    os.rmdir(name, dir_fd=fd)
            else:
                os.unlink(name, dir_fd=fd)
        finally:
            os.close(fd)

    def close(self) -> None:
        """Take the whole stage away."""
        remove_leftover(self.root)
        self._mounted.clear()
        self._skeletons.clear()


def remove_leftover(root: Path) -> None:
    """Take away a stage whose record is gone, or never was."""
    if not root.exists():
        return
    if root.is_mount():
        _detach(str(root))
    root.rmdir()
