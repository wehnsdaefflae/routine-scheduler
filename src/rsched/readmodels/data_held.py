"""How much disk one routine or conversation holds: its own directory, and the scratch folders of
its runs.

Measured in blocks on disk, so a sparse file counts what it occupies and a file with several names
counts once. The walk never follows a link and never leaves the directory's own filesystem. The BAR
is what one of them may hold before it is named; what could not be measured in time is unknown,
and unknown is never heavy.
"""

from __future__ import annotations

import os
import shutil
import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from rsched.core import bounded, diskfloor, scratch

#: What one routine may hold before it is named, and the share of its filesystem where that is
#: less: on a small disk the fixed figure would be most of it.
BAR_BYTES = 10 * 1024 ** 3
BAR_SHARE = 0.05

#: How long one routine's folders are walked before the reading is given up.
WALK_SECONDS = 60.0

#: What the scratch folders are called among a routine's parts.
SCRATCH_PART = "temporary files"

#: How many parts a reading names, largest first.
_PARTS_NAMED = 3

#: The unit `st_blocks` counts in, whatever the filesystem's own block size.
_BLOCK = 512


@dataclass(frozen=True)
class Held:
    """What one routine holds: `total` bytes on disk, and its `parts` — the entries of its own
    directory, and its scratch folders as one — largest first.
    """

    total: int
    parts: tuple[tuple[str, int], ...]

    def said(self, bar_bytes: int) -> str:
        """The reading in words, against the bar it is held to."""
        named = ", ".join(f"{name} {diskfloor.size(held)}"
                          for name, held in self.parts[:_PARTS_NAMED])
        return (f"holds {diskfloor.size(self.total)}, its bar is {diskfloor.size(bar_bytes)}"
                + (f" — the largest: {named}" if named else ""))


def bar(home: Path) -> int | None:
    """What a routine of `home` may hold before it is named; None when the filesystem cannot be
    measured.
    """
    try:
        total = shutil.disk_usage(home).total
    except OSError:
        return None
    return min(BAR_BYTES, int(total * BAR_SHARE))


def holders(home: Path) -> list[Path]:
    """The directories of `home` that are a routine's or a conversation's own."""
    try:
        return sorted(entry for entry in home.iterdir()
                      if not entry.name.startswith(".") and (entry / "routine.yaml").is_file())
    except OSError:
        return []


def held(routine_dir: Path, *, seconds: float = WALK_SECONDS) -> Held | None:
    """What the routine at `routine_dir` holds, or None when it could not be measured within
    `seconds`.
    """
    return bounded.within_seconds(seconds, lambda expired: _measure(routine_dir, expired))


def _measure(routine_dir: Path, expired: Callable[[], bool]) -> Held | None:
    seen: set[tuple[int, int]] = set()
    parts: dict[str, int] = {}
    try:
        device = routine_dir.lstat().st_dev
        with os.scandir(routine_dir) as entries:
            own = [(entry.name, Path(entry.path)) for entry in entries]
        tmp = [(SCRATCH_PART, made) for run in _run_names(routine_dir)
               if (made := scratch.folder(routine_dir, run)).is_dir()]
    except OSError:
        return None
    for name, path in (*own, *tmp):
        size = _tree(path, device if name != SCRATCH_PART else None, seen, expired)
        if size is None:
            return None
        parts[name] = parts.get(name, 0) + size
    ranked = tuple(sorted(parts.items(), key=lambda part: (-part[1], part[0])))
    return Held(sum(parts.values()), ranked)


def _run_names(routine_dir: Path) -> list[str]:
    try:
        return [entry.name for entry in (routine_dir / "runs").iterdir()]
    except OSError:
        return []


def _tree(top: Path, device: int | None, seen: set[tuple[int, int]],
          expired: Callable[[], bool]) -> int | None:
    """The bytes on disk under `top`, itself included; None once the time is up. A file met before
    under another name counts nothing, and nothing on another filesystem than `device` is entered.
    """
    try:
        first = top.lstat()
    except OSError:
        return 0
    if device is None:
        device = first.st_dev
    total = _blocks(first, seen)
    stack = [top] if stat.S_ISDIR(first.st_mode) else []
    while stack:
        if expired():
            return None
        try:
            with os.scandir(stack.pop()) as entries:
                for entry in entries:
                    try:
                        found = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    total += _blocks(found, seen)
                    if stat.S_ISDIR(found.st_mode) and found.st_dev == device:
                        stack.append(Path(entry.path))
        except OSError:
            continue
    return total


def _blocks(found: os.stat_result, seen: set[tuple[int, int]]) -> int:
    """What one entry occupies; nothing for a file already counted under another name."""
    if found.st_nlink > 1 and not stat.S_ISDIR(found.st_mode):
        key = (found.st_dev, found.st_ino)
        if key in seen:
            return 0
        seen.add(key)
    return found.st_blocks * _BLOCK
