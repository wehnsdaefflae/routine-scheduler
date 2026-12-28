"""A folder that never answers, as on a network mount that is slow or gone."""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def unanswering(monkeypatch, folder: Path) -> Iterator[list]:
    """While open, listing `folder` blocks; yields the calls made for it. The blocked calls answer
    at the end, so no thread outlives the test."""
    answered, asked = threading.Event(), []
    real = os.scandir

    def scandir(path="."):
        if Path(os.fspath(path)) == folder:
            asked.append(path)
            answered.wait(20)
        return real(path)

    monkeypatch.setattr(os, "scandir", scandir)
    try:
        yield asked
    finally:
        answered.set()
