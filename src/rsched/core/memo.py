"""Stat-fingerprint memoization — the read-model caching discipline.

A derived view is recomputed only when any of its input files changed, judged by the
same fingerprint the registry uses (inode + mtime_ns + size — atomic tmp+rename rewrites
always change the inode, appends change size/mtime). Values are returned as PRIVATE COPIES
so a cached result can never be mutated by one consumer under another's feet (`copy_value`
below — `deepcopy`'s result for JSON data, reached without its per-node dispatch); the cache
is process-local and bounded (LEAST-RECENTLY-USED evicted) — a pure cache, deletable state.

Least-recently-USED, not oldest-inserted, and the difference is the whole point of the
bound: a Python dict does not reorder on re-assignment, so an entry's eviction position
would be fixed at its first insert. The expensive keys are the ones fetched EARLY — the
library lint and the util catalog land on the first routine-page open of a boot — while the
cheap per-dir keys (`decisions:runs:` ×143, `recipe-log:` ×35, `recipe-baseline:` ×35 per
day) arrive later and in bulk. Evicting by insert order would therefore throw out a 4-second
recompute to keep a dozen stats. A RECOMPUTE is a use too: the stale entry leaves before the
fresh one enters, so a key whose sources moved neither keeps the eviction position it had
reached nor evicts a bystander to make room for itself.

The deep copies are made outside the module lock: a large value's copy never queues an
unrelated key's lookup behind it. Copying a cached value unlocked is safe because nothing
ever mutates one — each is a private copy (or, shared, immutable by contract).

Misses are SINGLE-FLIGHT per key: the first caller computes while every concurrent caller
for the same key waits on it, then re-reads the fresh entry. A burst of identical requests
(every open console tab refetching `/api/questions` on one bus event — 10-20 in flight on
2026-09-14, each a 265 ms catalog walk under the GIL, each starving the others) therefore
costs ONE compute. A waiter re-stats after the wait: the fingerprint that vouches for a
value must describe the sources as they were before THAT value's compute, never before
the queue.
"""

from __future__ import annotations

import copy
import threading
from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from typing import Any

_MAX_ENTRIES = 512

_lock = threading.Lock()
_cache: dict[str, tuple[tuple, object]] = {}
# one in-progress compute per key (see the module docstring); keys come and go with run dirs,
# so the table is swept of unheld locks once it reaches the cache's own bound
_flights: dict[str, threading.Lock] = {}


def fingerprint(paths: Sequence[Path]) -> tuple:
    """The inputs' identity: (path, inode, mtime_ns, size) per file, a missing marker for
    absent ones — so a file appearing, vanishing, growing, or being atomically replaced
    all invalidate.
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
    """Like `memoized`, but the caller DESCRIBES its sources instead of listing them.

    For a view whose sources cannot be judged by stat alone. `decisions_read` has one: most of
    its sources are per-run `status.json` files, which a live run rewrites every turn while
    changing nothing the view derives — so a stat fingerprint invalidated the most-read model
    in the console on nearly every request, and the single-flight queue then turned N
    concurrent readers into N SERIAL recomputes (F1049, measured at 229x).

    `describe` is called once per entry attempt and AGAIN after a wait, for the same reason a
    waiter re-stats: the description that vouches for a value must describe the sources as
    they were before THAT value's compute. It must be cheap, pure, and total — it runs on
    every request to this key.
    """
    return _memoized(key, describe, compute, share=False)


def memoized_shared[T](key: str, paths: Sequence[Path], compute: Callable[[], T]) -> T:
    """Like `memoized`, but the cached value itself is returned (no deep copy) — for big
    flat record lists where copying per request would cost what the memo saves. The
    caller's contract: treat the result as IMMUTABLE.
    """
    return _memoized(key, partial(fingerprint, paths), compute, share=True)


def copy_value[T](value: T) -> T:
    """A private copy of a cached value — `copy.deepcopy`'s result, reached the cheap way.

    A read model is JSON data: dicts, lists, strings, numbers, bools and None. Those have no
    `__deepcopy__`, no `__reduce_ex__` worth consulting and no class to reconstruct, yet
    `copy.deepcopy` pays a dispatch, a memo write and a `_keep_alive` append for every one of
    them — 777,912 calls to serve the item catalogue once. This walks the plain shapes directly
    and hands anything else to `deepcopy` WITH THE SAME MEMO, so an exotic leaf is copied by the
    protocol that knows it.

    The memo is what makes the result indistinguishable rather than merely equal: a container
    reached twice is copied once and aliased twice, exactly as `deepcopy` does it (284 of the
    item payload's 44,217 containers are shared, changelog rows cited by several items), and a
    cycle terminates instead of recursing forever. `deepcopy`'s `_keep_alive` is not needed
    here: the memo is keyed by `id`, and every original stays reachable from `value` for the
    whole walk, so no id can be reused under the copy.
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


_MISS = object()


def _take(key: str, fp: tuple) -> object:
    """The cached value for `key` while `fp` still vouches for it, moved to the youngest end
    (this is what makes the bound LRU) — else `_MISS`. The caller holds `_lock`.
    """
    hit = _cache.get(key)
    if hit is None or hit[0] != fp:
        return _MISS
    _cache[key] = _cache.pop(key)
    return hit[1]


def _store(key: str, fp: tuple, value: object) -> None:
    """Cache `value` at the youngest end, evicting the least recently used to stay in bound.
    The key's own stale entry leaves FIRST — assigning over it would keep the eviction position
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


def _memoized[T](key: str, describe: Callable[[], tuple], compute: Callable[[], T],
                 *, share: bool) -> T:
    fp = describe()
    with _lock:
        value = _take(key, fp)
        flight = _flight(key) if value is _MISS else None
    if flight is None:
        return value if share else copy_value(value)  # type: ignore[return-value]
    waited = not flight.acquire(blocking=False)
    if waited:
        flight.acquire()   # a leader is computing this key: take its result, not a second walk
    try:
        if waited:
            fp = describe()   # time passed in the queue — re-describe the sources now
            with _lock:
                value = _take(key, fp)
            if value is not _MISS:
                return value if share else copy_value(value)  # type: ignore[return-value]
        fresh = compute()
        kept = fresh if share else copy_value(fresh)
        with _lock:
            _store(key, fp, kept)
    finally:
        flight.release()
    return fresh


def stat_memoized[T](scope: str, table: dict[str, tuple[tuple, T]], key: str, fp: tuple,
                     compute: Callable[[], T]) -> T:
    """`compute()`'s result for `key` in a CALLER-OWNED stat-validated table, single-flight.

    The table and its copy discipline stay with the caller — the registry's four memos are
    pruned by a whole-home walk that only it can do, and read by name in its tests. What this
    adds is the miss protocol above: one compute per key, every concurrent miss waiting on it.
    A waiter accepts the leader's entry only when the leader's fingerprint equals its own, so
    a source that moved while the leader computed costs a second compute rather than serving a
    value no stat vouches for.
    """
    hit = table.get(key)
    if hit is not None and hit[0] == fp:
        return hit[1]
    with _lock:
        flight = _flight(f"{scope}\x00{key}")
    waited = not flight.acquire(blocking=False)
    if waited:
        flight.acquire()       # a leader holds this key: take its result, not a second compute
    try:
        if waited:
            hit = table.get(key)
            if hit is not None and hit[0] == fp:
                return hit[1]
        value = compute()
        table[key] = (fp, value)
    finally:
        flight.release()
    return value


def tree_paths(root: Path, *patterns: str) -> list[Path]:
    """`root` itself plus every file under it matching `patterns` — the fingerprint list
    for a view derived from a whole DIRECTORY (a library's docs, a util tree). The root is
    included so a file appearing or vanishing invalidates even when nothing that survives
    changed; the stats cost a few hundred microseconds against parses that cost seconds.
    """
    out = [root]
    for pattern in patterns:
        out.extend(sorted(root.glob(pattern)))
    return out


def run_tree(run_dir: Path) -> list[Path]:
    """`run_dir` plus every child run's dir beneath it, depth first in creation order. A child
    lives at `sub/<n>/` — `n` is the tree-wide counter, so numeric order is creation order and
    `10` comes after `2` — and its own children nest under ITS `sub/`. Only those numbered dirs
    are entered: a child's working files (artifacts, clones, spilled output) are never walked.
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
    """Every transcript that feeds a run-scoped read-model: each level of the run tree's, gz
    variant included (retention swaps the raw file for .gz) and absent ones too, so a file
    appearing invalidates like one changing.
    """
    return [d / name for d in run_tree(run_dir)
            for name in ("transcript.jsonl", "transcript.jsonl.gz")]


def reset() -> None:
    """Drop everything (tests)."""
    with _lock:
        _cache.clear()
        _flights.clear()
