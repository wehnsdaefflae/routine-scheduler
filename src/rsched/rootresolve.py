"""Resolving MANY filesystem roots at once, because one of them may live on a network mount.

A folder grant is compiled by OPENING its root, so every guard question about one resolves it
(`entities._spellings` → `Path.resolve()`). On a local path that is microseconds. On a
`fuse.sshfs` mount it is a network attribute fetch, and this instance has roots on one: measured
over a whole registry scan with the kernel's fuse attribute cache EXPIRED, four such paths cost
452 ms of the scan's 459 ms of resolution — 210 ms, 181 ms, 34 ms and 27 ms each, against 0.7 ms
for the busiest local path called eleven times.

Two consequences shape this module, and both are measurements rather than preferences:

* **Memoizing the calls would buy nothing.** Across that scan the 84 resolutions covered 48
  distinct paths, and the whole cost attributable to the repeats was 2 ms. The expensive paths
  are each resolved ONCE; what is slow is the single resolution, not a redundant one.
* **The cost RECURS, so a process-lifetime cache would have to lie to help.** The kernel's fuse
  attribute cache and the mount's own directory cache both expire, however long the mount sets
  them, so the same path is slow again once its entry lapses. Caching the resolution for the life
  of the process would hide a root that was re-pointed underneath it — and stamping the path to
  check is a cold `lstat` on the same network mount, which is the cost being avoided.

What is left is the one thing that changes nothing about WHAT is resolved: resolve the roots
CONCURRENTLY. A resolution is a syscall sequence that releases the GIL, so threads overlap the
network waits; every path is still resolved, as freshly as before, and only the wall time
changes. The sequential total becomes roughly the slowest single path.

A thread per root would be the wrong shape — a routine may grant many — so the pool is bounded,
and a single path takes the direct route with no pool at all: the common case must not pay for
the uncommon one.
"""

from __future__ import annotations

from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .paths import expand

#: How many resolutions may be in flight. Chosen for what is being overlapped: these are
#: network round trips, not computation, so the useful width is "as many slow roots as a config
#: plausibly has" rather than a core count. Eight covers every routine on this instance with
#: room over, and bounds the thread count a scan of thirty configs can create.
MAX_PARALLEL = 8


def resolve_many(paths: Iterable[Path], *, max_parallel: int = MAX_PARALLEL) -> dict[Path, Path]:
    """Each path mapped to what the kernel would open, resolved concurrently.

    A path that cannot be resolved — a symlink loop, an unreadable component, a dead mount —
    maps to ITSELF rather than being dropped or raising. That is the same answer the sequential
    code gives for such a path, and it matters more here than in a single resolution: one dead
    network mount among a routine's roots must not cost the caller the answers about the others.

    The result is keyed by the path as GIVEN, so a caller can pair answers with its own inputs
    without re-deriving them.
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
    """Each entry mapped to EVERY spelling of it — as written (expanded) and as the kernel
    opens it — with the resolutions overlapped.

    Both spellings, because a folder grant is compiled into a Landlock rule by OPENING its root,
    which follows symlinks: a root at `/tmp/x` pointing at a credential store mounts the store.
    A caller comparing only the written form would miss exactly that, and a caller comparing
    only the resolved one would miss a store named openly.

    This pairing lives HERE rather than beside its caller because it is the same
    responsibility as `resolve_many` — knowing what resolving a path costs and how to do it for
    many at once — and the caller is a question about credential stores, not about filesystems.
    The entries are returned keyed as GIVEN, `~` and all, so the caller pairs answers with its
    own inputs.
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
