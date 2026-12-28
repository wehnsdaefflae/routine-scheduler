"""Mounts, made without ever following a symbolic link.

The supervisor mounts as root onto paths that lie in a directory the user owns. A link put there
would lead the mount over the guest's own files, so every path is walked entry by entry and the
mount is made on the open directory, never on its name.
"""
from __future__ import annotations

import ctypes
import os
import re
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

NOSUID = 0x2
NODEV = 0x4
NOEXEC = 0x8
_REC = 0x4000
PRIVATE = 1 << 18
SLAVE = 1 << 19
SHARED = 1 << 20
_DETACH = 0x2
_NOFOLLOW = 0x8

#: System calls without a wrapper in every C library; one number each on x86-64 and arm64.
_OPEN_TREE = 428
_MOVE_MOUNT = 429
_MOUNT_SETATTR = 442
_OPEN_TREE_CLONE = 0x1
_AT_EMPTY_PATH = 0x1000
_MOVE_FROM_FD_TO_FD = 0x4 | 0x40
_READ_ONLY = 0x1 | 0x2 | 0x4            # and nosuid, nodev

_ESCAPED = re.compile(r"\\([0-7]{3})")


class _MountAttr(ctypes.Structure):
    _fields_ = tuple((name, ctypes.c_uint64)
                     for name in ("set", "clear", "propagation", "userns_fd"))


class LinkInPathError(OSError):
    """A path that must be real holds a symbolic link, or a file where a folder belongs."""


def _libc() -> ctypes.CDLL:
    return ctypes.CDLL(None, use_errno=True)


def mount(source: str, target: str, fstype: str = "", flags: int = 0, data: str = "") -> None:
    """The system call. Raises OSError naming the target."""
    done = _libc().mount(source.encode(), os.fsencode(target), fstype.encode() or None,
                         ctypes.c_ulong(flags), data.encode() or None)
    if done != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), target)


def unmount(target: str) -> None:
    """Unmount the topmost mount at `target`. Raises OSError, EBUSY while it is in use. Only for a
    namespace in which nobody can move `target` meanwhile; `detach` is for the others.
    """
    if _libc().umount2(os.fsencode(target), _NOFOLLOW) != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), target)


def propagate(kind: int) -> None:
    """Set how every mount of this namespace passes changes on: PRIVATE, SLAVE or SHARED."""
    mount("none", "/", flags=kind | _REC)


def _enter(at: int, name: str, path: str) -> int:
    try:
        # O_DIRECTORY also makes a virtio-fs submount appear, which O_PATH alone would not.
        return os.open(name, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=at)
    except NotADirectoryError as exc:
        raise LinkInPathError(exc.errno, f"{name!r} is a link or a file there", path) from None
    except OSError as exc:
        raise OSError(exc.errno, exc.strerror, path) from None


@contextmanager
def folder(path: str, *, make_for: int | None = None, beneath: int | None = None) -> Iterator[int]:
    """An fd on the directory `path`, reached through no link; missing parts are made and given
    to the uid `make_for`. With `beneath`, `path` is read below that open directory.
    """
    at = os.open("/", os.O_PATH | os.O_CLOEXEC) if beneath is None else os.dup(beneath)
    try:
        for name in filter(None, path.split("/")):
            if make_for is not None:
                try:
                    os.mkdir(name, 0o755, dir_fd=at)
                    os.chown(name, make_for, make_for, dir_fd=at, follow_symlinks=False)
                except FileExistsError:
                    pass
            deeper = _enter(at, name, path)
            os.close(at)
            at = deeper
        yield at
    finally:
        os.close(at)


@contextmanager
def entry(path: str, *, beneath: int | None = None) -> Iterator[int]:
    """An fd on the existing folder or file `path`, reached through no link."""
    parent, name = os.path.split(path.rstrip("/"))
    with folder(parent, beneath=beneath) as at:
        try:
            found = os.open(name, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=at)
        except OSError as exc:
            raise OSError(exc.errno, exc.strerror, path) from None
        try:
            mode = os.fstat(found).st_mode
            if stat.S_ISLNK(mode):
                raise LinkInPathError(0, "it is a symbolic link", path)
            if stat.S_ISDIR(mode):
                deeper = _enter(at, name, path)
                os.close(found)
                found = deeper
            yield found
        finally:
            os.close(found)


def _by_fd(fd: int) -> str:
    return f"/proc/self/fd/{fd}"


def _call(number: int, *args: object, about: str) -> int:
    done = int(_libc().syscall(ctypes.c_long(number), *args))
    if done < 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), about)
    return done


@contextmanager
def _copy(source: int) -> Iterator[int]:
    """A new mount of the open folder or file `source`, not in any place yet."""
    made = _call(_OPEN_TREE, ctypes.c_int(source), b"",
                 ctypes.c_uint(_OPEN_TREE_CLONE | _AT_EMPTY_PATH | os.O_CLOEXEC), about="a folder")
    try:
        yield made
    finally:
        os.close(made)


@contextmanager
def apart(source: int, *, read_only: bool) -> Iterator[int]:
    """A new mount of `source` for another namespace, to be given its place there by `put`.

    It is complete before anybody there sees it: the user's programs would use a moment in which it
    is writable. And it is PRIVATE: what is mounted below `source` afterwards would otherwise
    appear in it too, writable, also when this one is for reading.
    """
    with _copy(source) as made:
        attr = _MountAttr(set=_READ_ONLY if read_only else 0, propagation=PRIVATE)
        _call(_MOUNT_SETATTR, ctypes.c_int(made), b"", ctypes.c_uint(_AT_EMPTY_PATH),
              ctypes.byref(attr), ctypes.c_size_t(ctypes.sizeof(attr)), about="a folder")
        yield made


def put(made: int, target: str, *, make_for: int) -> int:
    """Give the new mount `made` its place at `target`, which is made for the uid `make_for` when it
    is missing. Returns the mount's id, by which `detach` finds it again.
    """
    with _place(made, target, make_for) as at:
        _call(_MOVE_MOUNT, ctypes.c_int(made), b"", ctypes.c_int(at), b"",
              ctypes.c_uint(_MOVE_FROM_FD_TO_FD), about=target)
    return mount_id(made)


def bind(source: int, target: str, *, make_for: int) -> int:
    """Mount the open folder or file `source` at `target`, both in this namespace (`put`)."""
    with _copy(source) as made:
        return put(made, target, make_for=make_for)


@contextmanager
def _place(source: int, target: str, make_for: int) -> Iterator[int]:
    """An fd on `target`, a mount point for `source`, made when it is missing."""
    if stat.S_ISDIR(os.fstat(source).st_mode):
        with folder(target, make_for=make_for) as at:
            yield at
        return
    parent, name = os.path.split(target)
    with folder(parent, make_for=make_for) as beneath:
        try:
            os.close(os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_CLOEXEC,
                             0o644, dir_fd=beneath))
            os.chown(name, make_for, make_for, dir_fd=beneath, follow_symlinks=False)
        except FileExistsError:
            pass
        with entry(name, beneath=beneath) as at:
            yield at


def detach(held: Mounted) -> bool:
    """Take the mount `held` away while programs may still use it. False when it is not at its path
    any more: the user can rename the folders above it, and put a link to another mount there.
    """
    try:
        with entry(held.path) as at:
            if mount_id(at) != held.id:
                return False
            if _libc().umount2(_by_fd(at).encode(), _DETACH) != 0:
                code = ctypes.get_errno()
                raise OSError(code, os.strerror(code), held.path)
    except (FileNotFoundError, LinkInPathError):
        return False
    return True


def mount_id(fd: int) -> int:
    """The id of the mount an open file lies on."""
    for line in Path(f"/proc/self/fdinfo/{fd}").read_text(encoding="ascii").splitlines():
        if line.startswith("mnt_id:"):
            return int(line.split()[1])
    raise OSError(0, "the kernel names no mount", _by_fd(fd))


@dataclass(frozen=True)
class Mounted:
    """One line of this namespace's mount table."""

    id: int
    device: str
    path: str
    fstype: str


def table(text: str | None = None) -> list[Mounted]:
    """Every mount of this namespace, a parent before what is mounted on it."""
    if text is None:
        text = Path("/proc/self/mountinfo").read_text(encoding="utf-8", errors="surrogateescape")
    rows = []
    for line in text.splitlines():
        words = line.split(" ")
        path = _ESCAPED.sub(lambda m: chr(int(m[1], 8)), words[4])
        rows.append(Mounted(id=int(words[0]), device=words[2], path=path,
                            fstype=words[words.index("-") + 1]))
    return rows
