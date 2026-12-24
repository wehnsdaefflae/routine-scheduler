"""Resolving MANY filesystem roots at once, because one of them may live on a network mount.

A folder grant is compiled by OPENING its root, so every guard question about one resolves it:
microseconds on a local path, a network round trip on a mounted share. Each expensive path is
resolved only once, and its cost recurs as the mount's caches expire, so neither memoizing the
calls nor caching for the life of the process would help without hiding a re-pointed root.
What changes nothing about WHAT is resolved is resolving CONCURRENTLY: a resolution releases
the GIL, so the waits overlap and the total becomes roughly the slowest single path.
"""

from __future__ import annotations

from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .paths import expand

#: How many resolutions may be in flight. These are network round trips, not computation, so
#: the useful width is "as many slow roots as a config plausibly has", not a core count — and
#: it bounds the threads a scan of many configs can create.
MAX_PARALLEL = 8


def resolve_many(paths: Iterable[Path], *, max_parallel: int = MAX_PARALLEL) -> dict[Path, Path]:
    """Each path mapped to what the kernel would open, resolved concurrently and keyed by the
    path as GIVEN.

    A path that cannot be resolved — a symlink loop, an unreadable component, a dead mount —
    maps to ITSELF: one dead mount among a routine's roots must not cost the caller the
    answers about the others. A single path is resolved on the calling thread, with no pool.
    """
    wanted = list(dict.fromkeys(paths))
    if not wanted:
        return {}
    if len(wanted) == 1:
        return {wanted[0]: _resolved(wanted[0])}
    with ThreadPoolExecutor(max_workers=min(max_parallel, len(wanted)),
                            thread_name_prefix="rootresolve") as pool:
        return dict(zip(wanted, pool.map(_resolved, wanted), strict=True))


def spellings_many(paths: Iterable[str | Path],
                   *, max_parallel: int = MAX_PARALLEL) -> dict[str | Path, set[Path]]:
    """Each entry, keyed as GIVEN (`~` and all), mapped to EVERY spelling of it: as written
    (expanded) and as the kernel opens it.

    Both, because opening a root follows symlinks: a root that merely points at a credential
    store mounts the store. Comparing only the written form misses that; comparing only the
    resolved one misses a store named openly.
    """
    written = {entry: expand(entry) for entry in paths}
    opened = resolve_many(written.values(), max_parallel=max_parallel)
    return {entry: {path, opened.get(path, path)} for entry, path in written.items()}


def _resolved(path: Path) -> Path:
    """One path as the kernel opens it, or the path itself when it cannot be resolved."""
    try:
        return path.resolve()
    except (OSError, RuntimeError):
        return path
