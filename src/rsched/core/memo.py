"""Stat-fingerprint memoization — the read-model caching discipline.

A derived view is recomputed only when one of its input files changed (inode, mtime_ns, size).
A hit is a PRIVATE COPY unless the caller declared the value immutable, so no consumer mutates
another's result. The cache is process-local, bounded and evicts the least recently USED entry
— a recompute is a use. A miss is SINGLE-FLIGHT per key: concurrent callers wait on the first
compute, then describe their sources again, so the fingerprint that vouches for a value was
taken before THAT value's compute. Copies are made outside the module lock.
"""

from __future__ import annotations

import copy
import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import Any

_MAX_ENTRIES = 512

_lock = threading.Lock()
#: key -> (the fingerprint that vouches for the value, the value). Insertion order is use order.
_cache: dict[str, tuple[tuple, object]] = {}
#: One in-progress compute per key. Keys come and go with run dirs, so the table is swept of
#: unheld locks once it reaches the cache's own bound.
_flights: dict[str, threading.Lock] = {}

_MISS = object()


def fingerprint(paths: Sequence[Path]) -> tuple:
    """The inputs' identity: (path, inode, mtime_ns, size) per file and a missing marker for an
    absent one — so a file appearing, vanishing, growing or being atomically replaced all
    invalidate.
    """
    out: list[tuple] = []
    for p in paths:
        try:
            st = p.stat()
            out.append((str(p), st.st_ino, st.st_mtime_ns, st.st_size))
        except OSError:
            out.append((str(p), None))
    return tuple(out)


def memoized[T](key: str, paths: Sequence[Path], compute: Callable[[], T]) -> T:
    """`compute()`'s result for `key`, reused while every path in `paths` is unchanged."""
    return _memoized(key, partial(fingerprint, paths), compute, share=False)


def memoized_on[T](key: str, describe: Callable[[], tuple], compute: Callable[[], T]) -> T:
    """Like `memoized`, but the caller DESCRIBES its sources instead of listing them — for a
    view whose sources are rewritten without changing anything it derives, which a stat
    fingerprint would invalidate on nearly every request.

    `describe` runs on every request to the key and again after a wait, so it must be cheap,
    pure and total.
    """
    return _memoized(key, describe, compute, share=False)


def memoized_shared[T](key: str, paths: Sequence[Path], compute: Callable[[], T]) -> T:
    """Like `memoized`, but the cached value itself is returned — for big flat record lists
    where a copy per request would cost what the memo saves. The caller treats the result as
    IMMUTABLE.
    """
    return _memoized(key, partial(fingerprint, paths), compute, share=True)


def stat_memoized[T](scope: str, table: dict[str, tuple[tuple, T]], key: str, fp: tuple,
                     compute: Callable[[], T]) -> T:
    """`compute()`'s result for `key` in a CALLER-OWNED table, single-flight.

    The table, its pruning and its copy discipline stay with the caller; this adds only the
    miss protocol. A waiter accepts the leader's entry only when the leader's fingerprint
    equals its own, so a source that moved during the compute costs a second compute rather
    than serving a value no stat vouches for.
    """
    hit = table.get(key)
    if hit is not None and hit[0] == fp:
        return hit[1]
    with _lock:
        flight = _flight(f"{scope}\x00{key}")
    with _joined(flight) as waited:
        if waited:
            hit = table.get(key)
            if hit is not None and hit[0] == fp:
                return hit[1]
        value = compute()
        table[key] = (fp, value)
    return value


def copy_value[T](value: T) -> T:
    """A private copy of a cached value — `copy.deepcopy`'s result, reached the cheap way.

    A read model is JSON data, and `deepcopy` pays a dispatch and a memo write for every dict,
    list and scalar in it. This walks those plain shapes directly and hands anything else to
    `deepcopy` WITH THE SAME MEMO, so the result is indistinguishable rather than merely equal:
    a container reached twice is copied once and aliased twice, and a cycle terminates.
    """
    return _copy(value, {})


def _copy(v: Any, memo: dict[int, Any]) -> Any:
    t = type(v)
    if t is str or t is int or t is bool or t is float or v is None:
        return v          # immutable: shared, never copied — what deepcopy does too
    hit = memo.get(id(v))
    if hit is not None:
        return hit
    if t is dict:
        out_d: dict = {}
        memo[id(v)] = out_d        # registered BEFORE descending, or a cycle never ends
        for k, x in v.items():
            out_d[k] = _copy(x, memo)
        return out_d
    if t is list:
        out_l: list = []
        memo[id(v)] = out_l        # registered before the generator runs, so a cycle ends
        out_l.extend(_copy(x, memo) for x in v)
        return out_l
    return copy.deepcopy(v, memo)


def _take(key: str, fp: tuple) -> object:
    """The cached value for `key` while `fp` still vouches for it, moved to the youngest end
    (what makes the bound LRU) — else `_MISS`. The caller holds `_lock`.
    """
    hit = _cache.get(key)
    if hit is None or hit[0] != fp:
        return _MISS
    _cache[key] = _cache.pop(key)
    return hit[1]


def _store(key: str, fp: tuple, value: object) -> None:
    """Cache `value` at the youngest end, evicting the least recently used to stay in bound.
    The key's own stale entry leaves FIRST: assigning over it would keep the eviction position
    it had reached, and counting it would evict a bystander for room the key already holds.
    The caller holds `_lock`.
    """
    _cache.pop(key, None)
    while len(_cache) >= _MAX_ENTRIES:
        _cache.pop(next(iter(_cache)))
    _cache[key] = (fp, value)


def _flight(key: str) -> threading.Lock:
    """The single-flight lock for `key`, created on its first miss. The caller holds `_lock`."""
    flight = _flights.get(key)
    if flight is None:
        if len(_flights) >= _MAX_ENTRIES:
            for stale in [k for k, f in _flights.items() if not f.locked()]:
                del _flights[stale]
        flight = _flights[key] = threading.Lock()
    return flight


@contextmanager
def _joined(flight: threading.Lock) -> Iterator[bool]:
    """Hold `flight` for the body. Yields True when a leader held it first — its result may
    already answer, so the body looks again before it computes a second time.
    """
    waited = not flight.acquire(blocking=False)
    if waited:
        flight.acquire()
    try:
        yield waited
    finally:
        flight.release()


def _memoized[T](key: str, describe: Callable[[], tuple], compute: Callable[[], T],
                 *, share: bool) -> T:
    fp = describe()
    with _lock:
        value = _take(key, fp)
        flight = _flight(key) if value is _MISS else None
    if flight is None:
        return value if share else copy_value(value)  # type: ignore[return-value]
    with _joined(flight) as waited:
        if waited:
            fp = describe()   # time passed in the queue — describe the sources as they are now
            with _lock:
                value = _take(key, fp)
            if value is not _MISS:
                return value if share else copy_value(value)  # type: ignore[return-value]
        fresh = compute()
        kept = fresh if share else copy_value(fresh)
        with _lock:
            _store(key, fp, kept)
    return fresh


def tree_paths(root: Path, *patterns: str) -> list[Path]:
    """`root` itself plus every file under it matching `patterns` — the fingerprint list for a
    view derived from a whole DIRECTORY. The root is included so a file appearing or vanishing
    invalidates even when nothing that survives changed.
    """
    out = [root]
    for pattern in patterns:
        out.extend(sorted(root.glob(pattern)))
    return out


def run_tree(run_dir: Path) -> list[Path]:
    """`run_dir` plus every child run's dir beneath it, depth first in creation order. A child
    lives at `sub/<n>/` — `n` is the tree-wide counter, so numeric order is creation order —
    and its own children nest under ITS `sub/`. Only those numbered dirs are entered: a child's
    working files are never walked.
    """
    out = [run_dir]
    try:
        children = sorted((p for p in (run_dir / "sub").iterdir()
                           if p.name.isdigit() and p.is_dir()), key=lambda p: int(p.name))
    except OSError:
        return out
    for child in children:
        out += run_tree(child)
    return out


def transcript_paths(run_dir: Path) -> list[Path]:
    """Every transcript that feeds a run-scoped read model: each level of the run tree's, the
    `.gz` retention leaves and absent ones included, so a file appearing invalidates like one
    changing.
    """
    return [d / name for d in run_tree(run_dir)
            for name in ("transcript.jsonl", "transcript.jsonl.gz")]


def reset() -> None:
    """Drop every entry and flight — a test's clean slate."""
    with _lock:
        _cache.clear()
        _flights.clear()
