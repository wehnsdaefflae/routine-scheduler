"""A disk whose free space a test sets: what `shutil.disk_usage` answers while it is installed."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import NamedTuple

import pytest

GB = 1024 ** 3


class _Usage(NamedTuple):
    total: int
    used: int
    free: int


class FakeDisk:
    """One filesystem of `total` bytes. `free` is what it has now; `after_first` is what it has
    from the second measurement on, for a command that must see the disk fill while it runs."""

    def __init__(self, free: int, total: int = 100 * GB) -> None:
        self.total, self.free = total, free
        self.after_first: int | None = None
        self.looks = 0

    def usage(self, _path: Path) -> _Usage:
        self.looks += 1
        if self.after_first is not None and self.looks > 1:
            self.free = self.after_first
        return _Usage(self.total, self.total - self.free, self.free)


def install(monkeypatch: pytest.MonkeyPatch, free: int, total: int = 100 * GB) -> FakeDisk:
    """Put a `FakeDisk` in place of the real measurement for the length of one test."""
    disk = FakeDisk(free, total)
    monkeypatch.setattr(shutil, "disk_usage", disk.usage)
    return disk
