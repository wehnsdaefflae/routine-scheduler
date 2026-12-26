"""A git INDEX LOCK in a repo this instance commits to: whose it is, and whether it is
provably stale.

A git that dies holding `<gitdir>/index.lock` leaves it behind, and from then on every WRITE in
that repo fails while every read keeps working — so nothing notices. `libgit` removes one only
when all of `IndexLock.kept_because`'s conditions clear. Everything here is LEXICAL about other
processes' paths: resolving one through the filesystem would hang this scan on the very git
whose working directory sits on a hung share.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

#: How old an empty, unheld, unworked lock must be before it is removed — the margin for a
#: holder the process scan cannot see: git run outside the container, or over a network mount.
#: An rsched git call ends within its timeout plus its termination grace, about a minute.
STALE_AFTER_S = 600

_PROC = Path("/proc")

#: git's global options whose value is the NEXT argument when not given as `--opt=value`.
#: Reading them stops at the first word that is not an option: the subcommand.
_VALUED = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env"})


@dataclass(frozen=True)
class IndexLock:
    """One `index.lock` as found. `holders` are the visible git processes working in its repo;
    `blind` means there was no process table to read at all. `ino`/`mtime_ns` identify the file,
    so a removal can refuse a lock that was replaced after it was inspected.
    """

    path: Path
    age_s: float
    size: int
    holders: tuple[int, ...]
    blind: bool
    ino: int
    mtime_ns: int

    def kept_because(self, *, held: bool) -> str:
        """Why this lock must stay — '' when it is provably stale. `held` is whether the caller
        holds the repo's commit lock (`paths.repo_lock_path`).
        """
        # Without the commit lock a cooperative writer may be between its `add` and `commit`.
        if not held:
            return "another writer holds this repo's commit lock"
        if self.blind:
            return "there is no process table to rule out a running git"
        if self.holders:
            pids = ", ".join(str(p) for p in self.holders)
            return f"a git process works in this repo (pid {pids})"
        # An interactive `git commit -a` writes the new index into the lock and keeps it while
        # its editor is open — the one legitimate long hold, and a person's to judge.
        if self.size:
            return (f"it holds {self.size} bytes of index, which is what an interactive `git "
                    "commit` keeps while its editor is open; once no git is running, remove it "
                    "by hand")
        if self.age_s < STALE_AFTER_S:
            return (f"it is younger than {STALE_AFTER_S // 60} min, so an unseen git may still "
                    "hold it; the next commit after that removes it")
        return ""

    def describe(self) -> str:
        """The lock as a report names it: its path, age and whether it holds an index."""
        content = f"{self.size} bytes" if self.size else "empty"
        return f"{self.path} ({age_words(self.age_s)} old, {content})"


def age_words(seconds: float) -> str:
    """45 s · 12 min · 2 h 3 min · 3 d — how the reports say a lock's age."""
    s = int(seconds)
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min"
    if s < 86400:
        return f"{s // 3600} h {s % 3600 // 60} min"
    return f"{s // 86400} d"


class Repo(NamedTuple):
    """Where a repo is: its work-tree root and the git dir holding its index."""

    root: Path
    gitdir: Path


def locate(home: Path) -> Repo | None:
    """The repo ROOTED at `home`, or None. A repo further up is somebody else's: a run can delete
    its own `.git`, and the engine must not then write into whatever tree its directory lies in.
    A `.git` FILE (a linked worktree) is followed to the git dir it names — that is where the
    worktree's own index and its lock live.
    """
    root = Path(home).resolve()
    dot = root / ".git"
    if dot.is_dir():
        return Repo(root, dot)
    if not dot.is_file():
        return None
    try:
        text = dot.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not text.startswith("gitdir:"):
        return None
    return Repo(root, (root / text.removeprefix("gitdir:").strip()).resolve())


def inspect(home: Path) -> IndexLock | None:
    """The repo's index lock as it stands now, or None when there is none (or no repo)."""
    repo = locate(home)
    if repo is None:
        return None
    path = repo.gitdir / "index.lock"
    try:
        st = path.lstat()
    except OSError:
        return None
    holders, blind = _holders(repo)
    return IndexLock(path=path, age_s=max(0.0, time.time() - st.st_mtime), size=st.st_size,
                     holders=holders, blind=blind, ino=st.st_ino, mtime_ns=st.st_mtime_ns)


def remove(lock: IndexLock) -> bool:
    """Delete `lock` if the file is still the one inspected (same inode, mtime and size). A
    lock that changed in between is somebody's live one and stays.
    """
    try:
        st = lock.path.lstat()
        if (st.st_ino, st.st_mtime_ns, st.st_size) != (lock.ino, lock.mtime_ns, lock.size):
            return False
        lock.path.unlink()
    except OSError:
        return False
    return True


def _holders(bases: tuple[Path, ...]) -> tuple[tuple[int, ...], bool]:
    """Pids of the visible git processes working under any of `bases` — and whether the
    process table could not be read at all. A git works in a repo when its working directory,
    a `-C`, a `--git-dir`, a `--work-tree` or a `GIT_DIR` lies inside it.
    """
    try:
        entries = [p for p in _PROC.iterdir() if p.name.isdigit()]
    except OSError:
        return (), True
    found = []
    for entry in entries:
        try:
            if (entry / "comm").read_text(encoding="utf-8").strip() != "git":
                continue
        except OSError:
            continue                     # exited between the listing and the read
        if _works_in(entry, bases):
            found.append(int(entry.name))
    return tuple(sorted(found)), False


def _works_in(entry: Path, bases: tuple[Path, ...]) -> bool:
    """Whether the process at `/proc` `entry` works under one of `bases`: by its working
    directory, or by where its options or environment point git.
    """
    try:
        cwd = (entry / "cwd").readlink()
    except FileNotFoundError:
        return False                     # exited meanwhile
    except OSError:
        return True                      # another uid's git: it cannot be ruled out
    try:
        argv = [os.fsdecode(a) for a in (entry / "cmdline").read_bytes().split(b"\0") if a]
    except OSError:
        argv = []
    places = [cwd, *_option_places(cwd, argv[1:]), *_env_places(entry, cwd)]
    return any(_under(p, b) for p in places for b in bases)


def _option_places(cwd: Path, args: list[str]) -> list[Path]:
    """The directories git's own global options point one invocation at: `-C` (which composes
    with the ones before it), `--git-dir` and `--work-tree`, in either spelling.
    """
    out: list[Path] = []
    cur = cwd
    words = iter(args)
    for word in words:
        opt, eq, val = word.partition("=")
        if word in _VALUED:
            opt, val = word, next(words, "")
        elif not word.startswith("-"):
            break                        # the subcommand; what follows is not git's to read
        elif not eq:
            continue
        if opt == "-C":
            cur = cur / val
            out.append(cur)
        elif opt in ("--git-dir", "--work-tree"):
            out.append(cur / val)
    return out


def _env_places(entry: Path, cwd: Path) -> list[Path]:
    """The directories `GIT_DIR` and `GIT_WORK_TREE` point this process at."""
    try:
        env = (entry / "environ").read_bytes().split(b"\0")
    except OSError:
        return []
    return [cwd / os.fsdecode(var.split(b"=", 1)[1]) for var in env
            if var.startswith((b"GIT_DIR=", b"GIT_WORK_TREE="))]


def _under(path: Path, base: Path) -> bool:
    """Whether `path` is `base` or below it, by spelling alone — nothing is resolved."""
    p, b = os.path.normpath(path), os.path.normpath(base)
    return p == b or p.startswith(b.rstrip(os.sep) + os.sep)
