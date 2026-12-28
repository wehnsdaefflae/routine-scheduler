"""Whether a command runs in the virtual machine, as which user, and which folders that user sees.

A run's `Place` is settled once from its ROOT routine and never by a caller: `whole` is that
routine's `isolation: vm`, under which every command goes to the machine. Without it only a command
that drives the routine's screen does, and there is no third answer: what the machine cannot do is
refused, never run in the jail.
"""

from __future__ import annotations

import contextlib
import os
import stat
from collections.abc import Iterable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from rsched.permissions import rundepth
from rsched.sandbox import sealtable
from rsched.sandbox.refusal import SandboxRefusal

if TYPE_CHECKING:
    from rsched.config import RoutineConfig, ServerConfig

#: The library util that drives a routine's screen; whatever `calls:` it runs beside it.
SCREEN_UTIL = "desktop"
#: The permission that gives a routine a screen.
SCREEN_PERMISSION = "desktop-sessions"
#: The homes the machine knows its users by, and the `ServerConfig` field of each.
_HOMES = {"routines": "routines_home", "conversations": "conversations_home",
          "background": "background_home"}


class HeldLease(Protocol):
    """A run's lease as one of its commands needs it (`lease.RunLease`)."""

    def id(self) -> str:
        """The open lease, opened when it is not; raises `SandboxRefusal`."""

    def command(self) -> AbstractContextManager[None]:
        """Entered for as long as a command under it is composed and runs."""


@dataclass(frozen=True)
class Place:
    """One run's place in the machine. `lease` is None for a command outside any run (a gate)."""

    home: str
    slug: str
    whole: bool
    lease: HeldLease | None = None
    #: Was this routine GIVEN a screen (`desktop-sessions`)? What sends a command to the screen
    #: is its declared call tree, which a run writes itself — so the permission is carried here,
    #: beside the place, and asked by the one chooser. Without it the tree alone would open a
    #: screen for a routine the operator never gave one.
    may_screen: bool = False
    #: The directory, when it lies under none of the instance's homes — then there is no user
    #: to be had, because a user is named from (home, slug) and guessing the home would hand
    #: this run another routine's own one.
    homeless: str = ""

    @property
    def user(self) -> dict[str, str]:
        """The user as the protocol names it; refused for a directory under no home."""
        if self.homeless:
            raise SandboxRefusal(
                f"{self.homeless} lies under none of the instance's homes, so it has no user in "
                "the virtual machine. Move it under the routines, conversations or background "
                "home, or run it with `isolation: landlock` and no screen.")
        return {"home": self.home, "slug": self.slug}

    def takes(self, *, screen: bool) -> bool:
        """Does a command go to the machine? `screen` says that it drives the routine's screen —
        which sends it there only for a routine that HAS one; otherwise the command stays where
        the routine's `isolation` puts it and finds no screen, which is what it is told.
        """
        return self.whole or (screen and self.may_screen)

    def command(self) -> AbstractContextManager[None]:
        """Entered while a command of this place is composed and runs."""
        return contextlib.nullcontext() if self.lease is None else self.lease.command()


def place_of(server: ServerConfig, cfg: RoutineConfig) -> Place:
    """The place of a run of `cfg`, a ROOT routine. A background task shares its owner's user, so
    the two see the same home there.
    """
    owner = (cfg.owner or {}).get("dir")
    root = Path(owner) if owner else cfg.dir
    parent = os.path.realpath(root.parent)
    home = next((name for name, field in _HOMES.items()
                 if os.path.realpath(getattr(server, field)) == parent), "")
    whole = cfg.isolation == "vm"
    may_screen = SCREEN_PERMISSION in (cfg.permissions or [])
    if not home:
        # The user is named from (home, slug), so a directory under none of the homes used to
        # become `routines/<dirname>` — the SAME Linux user, home disk and screen as a real
        # routine of that name. A run from outside the homes (`run-once <dir>`, a relocated
        # routine, a test tree) gets no place at all instead, and is refused by name where one
        # is needed rather than borrowing somebody's.
        return Place("", root.name, whole=whole, may_screen=may_screen, homeless=str(root))
    return Place(home, root.name, whole=whole, may_screen=may_screen)


def withheld_names() -> frozenset[str]:
    """The entries of a routine's directory the machine never sees: those a run may not even read
    past the action that serves them.
    """
    return frozenset(s.name for s in sealtable.SEALS if s.jailed and s.reads)


#: What the HOST writes under a lock while a run's commands are working — and a lock does not
#: cross the share (unit 0: with the host holding SQLite's write lock the guest wrote anyway, the
#: host's commit failed and the guest's row was lost). Each is therefore read-only in the machine,
#: which settles it "one side only": the host side, which is the only side that locks against the
#: engine's own writers.
#:
#: - `.git`      the run-end autocommit, a web config commit and every migration take
#:               `.git/rsched-commit.lock` on the host; the `git` util inside the guest would
#:               take its own copy of the same lock and both would believe they held it.
#: - `inbox`     the daemon and the web layer file messages under `inbox/.lock` WHILE the run
#:               is working.
#: - `state/jobs.json`  the `job` action writes it on the host under `.git/rsched-jobs.lock`.
#:               A command that needs the job store has that action.
CROSS_WRITTEN = ("inbox", ".git")
#: The same, one level down: the entry that holds it is staged as a LIST with its other children
#: writable, because a folder shown whole leaves no room for a read-only child.
CROSS_WRITTEN_UNDER = {"state": ("jobs.json",)}


def _shareable(path: str) -> bool:
    """Is there a folder or a plain file at `path`, not behind a link? The rest is left out: one
    socket in a routine's directory must not cost it the whole tree.
    """
    try:
        mode = os.lstat(path).st_mode
    except OSError:
        return False
    return stat.S_ISDIR(mode) or stat.S_ISREG(mode)


def _entries(folder: str) -> list[str]:
    """What a routine's directory shows whole: its entries, without the previous runs, which are
    named one by one.
    """
    try:
        return [str(entry) for entry in Path(folder).iterdir() if entry.name != rundepth.RUNS_DIR]
    except OSError:
        return []


def _settle_cross_written(modes: dict[str, str], routine_dirs: set[str]) -> None:
    """Take the writable side away from what the HOST writes under a lock (`CROSS_WRITTEN`).

    A lock does not cross the share, so a file both sides write is lost work, not a race the
    kernel settles. Each is left READABLE — a command may look at its own git history or its
    inbox — and the write stays on the host alone, where the engine's own writers lock against
    each other. A folder that merely HOLDS such a file keeps its other children writable, so
    `state/` is shown as a list with `jobs.json` read-only beneath it.
    """
    for folder in routine_dirs:
        for name in CROSS_WRITTEN:
            if modes.get(f"{folder}/{name}") == "rw":
                modes[f"{folder}/{name}"] = "ro"
        for parent, names in CROSS_WRITTEN_UNDER.items():
            path = f"{folder}/{parent}"
            held = [name for name in names if _shareable(f"{path}/{name}")]
            # Only a folder that HOLDS one of them pays for it: a routine that keeps no jobs
            # sees its `state/` as plainly writable, which is one fewer entry in the tree.
            if modes.get(path) != "rw" or not held:
                continue
            modes[path] = "list"
            modes |= {str(child): "rw" for child in _entries(path)
                      if child.rsplit("/", 1)[-1] not in held}
            modes |= {f"{path}/{name}": "ro" for name in held}


def staged(spec: dict, *, routine_dirs: Iterable[str], required: Iterable[str]) -> list[dict]:
    """The protocol's TREE for a jail `spec` that names only this call's own folders.

    Each of `routine_dirs` is shown as a LIST with its entries beneath it, never as a whole folder:
    a seal beneath a folder shown whole ends when somebody on the host replaces the sealed file. One
    the jail opens whole, a child run's workspace, holds no seal and is shown whole here too.
    `required` ones are refused by name when they are missing; any other entry may have gone since
    the jail was composed.
    """
    modes: dict[str, str] = {}
    routine_dirs, required = set(routine_dirs), set(required)
    for path in spec["ro"]:
        if path not in routine_dirs:
            modes[path] = "ro"
            continue
        modes |= dict.fromkeys(_entries(path), "ro")
    modes |= dict.fromkeys(spec["rw"], "rw")
    for folder, names in (spec.get("under") or {}).items():
        modes |= {f"{folder}/{name}": "rw" for name in names}
    _settle_cross_written(modes, routine_dirs)
    whole = {path for path, mode in modes.items() if mode == "rw"}
    modes |= dict.fromkeys(routine_dirs & {*spec["ls"], *spec["ro"]} - whole, "list")
    hidden = {f"{folder}/{name}" for folder in routine_dirs for name in withheld_names()}
    return [{"path": path, "mode": mode, "optional": path not in required}
            for path, mode in sorted(modes.items())
            if path not in hidden and whole.isdisjoint(map(str, Path(path).parents))
            and (path in required or _shareable(path))]
