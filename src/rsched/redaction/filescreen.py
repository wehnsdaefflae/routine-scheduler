"""Screening ONE file for the credential values this instance stores, inside the daemon: the
caller names a path, the daemon opens it itself and answers with the NAMES of what the file
carries, the coverage of the comparison and the sha256 of the exact bytes read — never a
value. The caller submits no bytes, so it can confirm only a file already on disk inside an
authorized root. `clean` is said only when coverage is full, the whole file was read, nothing
matched and nothing changed underneath; every other outcome is `unknown`, and a path that
could not be read is `unknown` too, never "absent".
"""

from __future__ import annotations

import errno
import hashlib
import os
import stat
from dataclasses import dataclass, field
from pathlib import Path

from rsched.config.server import ServerConfig

from .needles import Needles, collect, secret_names

#: As far as a screen reads one file. Above the instance export's own 10 MiB exclusion on
#: purpose: the files that cutoff drops are the ones nothing else compares by value. A file
#: past the bound is reported `truncated`, which forces `unknown`.
MAX_SCREEN_BYTES = 64 * 1024 * 1024
#: One read. Big enough that the overlap is noise, small enough to bound the daemon's memory.
CHUNK_BYTES = 1024 * 1024

CLEAN, CARRIES, UNKNOWN = "clean", "carries", "unknown"


class ScreenRefusedError(ValueError):
    """The path may not be screened at all — relative, outside every authorized root, a
    symlink, or not a regular file. A refusal is not a finding and never a verdict about
    content. `code` is the stable reason; the message interpolates the path, so it is no
    basis for a branch or an assertion.
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class Screened:
    """One file's screening result. `carries` holds the NAMES a matched credential is stored
    under, never a value or an offset; `digest` binds the verdict to the bytes that were read.
    """

    path: str
    disposition: str
    carries: list[str] = field(default_factory=list)
    bytes_screened: int = 0
    digest: str = ""
    truncated: bool = False
    changed: bool = False
    coverage: str = "partial"
    unreadable_sources: list[str] = field(default_factory=list)
    error: str = ""

    def as_dict(self) -> dict:
        return {
            "path": self.path,
            "disposition": self.disposition,
            "carries": self.carries,
            "bytes_screened": self.bytes_screened,
            "digest": self.digest,
            "truncated": self.truncated,
            "changed": self.changed,
            "coverage": self.coverage,
            "unreadable_sources": self.unreadable_sources,
            "error": self.error,
        }


def authorized_roots(server: ServerConfig) -> tuple[Path, ...]:
    """The homes a screen may read inside: every routine-shaped tree and the library, as the
    server config names them — a path outside all of them is refused.
    """
    return tuple(Path(home).resolve() for home in (
        server.routines_home, server.conversations_home, server.background_home,
        server.libraries_home))


def _inside(resolved: Path, roots: tuple[Path, ...]) -> bool:
    return any(resolved == root or root in resolved.parents for root in roots)


def _open_regular(path: Path) -> int:
    """Open with the final component NOT followed, then prove the fd is a regular file. The
    check is on the OPEN DESCRIPTOR, so nothing can be swapped between a stat and an open, and
    O_NONBLOCK keeps a FIFO from blocking the open itself.
    """
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:   # the final component is a symlink and O_NOFOLLOW held
            raise ScreenRefusedError("symlink",
                                 f"{path} is a symlink — a screen follows nothing") from exc
        raise
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise ScreenRefusedError("not-a-regular-file", f"{path} is not a regular file")
    return fd


def _scan(fd: int, needles: Needles) -> tuple[list[str], int, str, bool]:
    """`(names carried, bytes read, sha256, truncated)` for the fd, read in chunks up to the
    byte bound. The buffer keeps `longest - 1` bytes of the previous chunk — exactly the
    overlap a credential straddling a read needs to be found.
    """
    hasher = hashlib.sha256()
    overlap = max(needles.longest - 1, 0)
    carries: list[str] = []
    tail = b""
    total = 0
    truncated = False
    while total < MAX_SCREEN_BYTES:
        chunk = os.read(fd, min(CHUNK_BYTES, MAX_SCREEN_BYTES - total))
        if not chunk:
            break
        total += len(chunk)
        hasher.update(chunk)
        window = tail + chunk
        for raw in needles.by_bytes:
            if raw in window:
                for name in needles.names_for(raw):
                    if name not in carries:
                        carries.append(name)
        tail = window[-overlap:] if overlap else b""
    else:
        truncated = bool(os.read(fd, 1))
    return sorted(carries), total, hasher.hexdigest(), truncated


def screen(path: str | Path, roots: tuple[Path, ...],
           needles: Needles | None = None) -> Screened:
    """Screen one path inside `roots`, against `needles` or a set collected over `roots`.

    Raises ScreenRefusedError for a path that may not be read at all. Every other failure is
    reported as `unknown` with its reason: a caller that gets an exception where it expected
    a verdict tends to treat the absence as safety. Containment is judged on the RESOLVED
    path, so a symlink pointing out of the roots is refused as outside them.
    """
    needles = needles if needles is not None else collect(routines_homes=roots)
    asked = Path(path)
    if not asked.is_absolute():
        raise ScreenRefusedError("not-absolute", "a screened path is absolute")
    resolved = Path(os.path.realpath(asked))
    if not _inside(resolved, roots):
        raise ScreenRefusedError("outside-roots", f"{asked} is outside every authorized root")
    out = Screened(path=str(asked), disposition=UNKNOWN,
                   coverage=needles.coverage, unreadable_sources=needles.unreadable())
    try:
        fd = _open_regular(asked)
    except OSError as exc:
        out.error = f"{type(exc).__name__}: {exc}"
        return out
    try:
        before = os.fstat(fd)
        out.carries, out.bytes_screened, out.digest, out.truncated = _scan(fd, needles)
        after = os.fstat(fd)
        out.changed = ((before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
                       != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns))
    except OSError as exc:
        out.error = f"{type(exc).__name__}: {exc}"
        return out
    finally:
        os.close(fd)
    if out.carries:
        out.disposition = CARRIES
    elif out.coverage == "full" and not out.truncated and not out.changed:
        out.disposition = CLEAN
    return out


def screen_report(paths: list[str], roots: tuple[Path, ...]) -> dict:
    """Screen several paths against ONE needle set — the stores are read once, not per path.

    A refused path is reported in `refused` rather than aborting the batch. The needle set's
    webhook-token sweep walks `roots` themselves: a routine's own `routine.yaml` holds the one
    credential the scheduler writes into a routine's tree, so the trees being screened are
    the trees those tokens live in.
    """
    needles = collect(routines_homes=roots)
    results, refused = [], []
    for path in paths:
        try:
            results.append(screen(path, roots, needles).as_dict())
        except ScreenRefusedError as exc:
            refused.append({"path": path, "code": exc.code, "reason": str(exc)})
    return {"screened": results, "refused": refused,
            "sources": secret_names(needles),
            "max_bytes": MAX_SCREEN_BYTES}
