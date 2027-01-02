"""THE DISK FLOOR: the free space under which a run's command is ended while its disk still fills.

A command may write as much as its run's folders have room for, and a download does not know how
much that is: left alone it fills the disk, and a full disk fails every run and the daemon's own
writes with it. So the seam that runs every command (`execution/process.run_jailed`) watches the
filesystems the command writes first — the one its run's scratch folder is on and the one it starts
in — and ends it when one of them has less free than its floor AND less than when the command
began.

The second half keeps the way out open. Under the floor a command that frees space, or that writes
next to nothing, runs to its end, so a run can still delete what it wrote.

The floor is the smaller of `FLOOR_BYTES` and `FLOOR_SHARE` of the filesystem: a small disk is not
closed by a figure meant for a large one. A filesystem that cannot be measured gives no verdict,
and a command with no run behind it is not watched (`watch`).
"""

from __future__ import annotations

import shutil
import time
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from rsched.core import scratch

#: The floor of a large filesystem: room for the daemon, the engine and a person's own work to
#: carry on while a run is told to stop writing.
FLOOR_BYTES = 5 * 1024 ** 3
#: The floor of a small one, as a share of its size.
FLOOR_SHARE = 0.05
#: How much a filesystem may lose across one command under the floor before the command is
#: ended: what a command that only reads, deletes or logs writes on the way.
SLACK_BYTES = 64 * 1024 ** 2
#: How often a running command's filesystems are measured. A disk filling at a gigabyte a
#: second loses two of them between looks, which the floor has room for.
LOOK_EVERY_S = 2.0


@dataclass(frozen=True, slots=True)
class Low:
    """One filesystem measured against its floor: a path on it, what it has free, and the floor."""

    path: Path
    free: int
    floor: int

    @property
    def said(self) -> str:
        """The measurement in words, for the run and the operator alike."""
        side = "under" if self.free < self.floor else "above"
        return (f"the disk holding {self.path} has {size(self.free)} free, {side} its floor of "
                f"{size(self.floor)}")


def size(count: int) -> str:
    """A byte count as a person reads it: gigabytes from one up, megabytes below."""
    gib = count / 1024 ** 3
    return f"{gib:.1f} GB" if gib >= 1 else f"{count / 1024 ** 2:.0f} MB"


def floor(total: int) -> int:
    """The floor of a filesystem `total` bytes large."""
    return min(FLOOR_BYTES, int(total * FLOOR_SHARE))


def measured(path: Path) -> Low | None:
    """What the filesystem `path` is on has free, against its floor — whether or not it is under
    it. None where it cannot be measured.
    """
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return None
    return Low(path, usage.free, floor(usage.total))


class Watch:
    """The filesystems one command may fill, each with what it had free when the command began."""

    def __init__(self, paths: Iterable[Path]) -> None:
        self._began: dict[int, Low] = {}
        for path in paths:
            try:
                device = path.stat().st_dev
            except OSError:
                continue
            if device not in self._began and (first := measured(path)) is not None:
                self._began[device] = first
        self._next_look = time.monotonic() + LOOK_EVERY_S
        #: What the last look found, for the note of the command it ended.
        self.found: Low | None = None

    def low(self) -> Low | None:
        """A watched filesystem that is under its floor and has lost more than `SLACK_BYTES`
        since the command began, else None. Measured once per `LOOK_EVERY_S`, however often it
        is asked.
        """
        if time.monotonic() < self._next_look:
            return None
        self._next_look = time.monotonic() + LOOK_EVERY_S
        for first in self._began.values():
            now = measured(first.path)
            if now is not None and now.free < now.floor and now.free < first.free - SLACK_BYTES:
                self.found = now
                return now
        return None


def watch(cwd: Path) -> Watch | None:
    """The watch for a command starting in `cwd`: the filesystem of its run's scratch folder and
    that of `cwd`. None outside a run — a command of the daemon's own has no run to tell.
    """
    made = scratch.current()
    return None if made is None else Watch((made, cwd))


def note(low: Low) -> str:
    """What a run is told about the command the floor ended: the finding, that a second try
    ends the same way, and the way out.
    """
    made = scratch.current()
    where = f" (its temporary files are in {made})" if made is not None else ""
    return (f"{low.said}, and it lost space while this ran. Running it again ends the same "
            f"way: first delete what this run no longer needs{where}. A command that frees "
            "space, or writes next to nothing, is never ended for this")
