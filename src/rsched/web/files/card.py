"""A run's files card: the paths the run touched, each with whether the console would open it.

A row on a local filesystem is checked on every request, so a deleted file or a revoked grant
shows at once. A row that may live on a network share never is, because one stat there can take
seconds: a background job checks it while someone looks at the card, and its verdict is kept for
at most `VERDICT_MAX_AGE_S`. Unknown is never servable: such a row reads None and gets no click.
Only the offer of a click can lag; the route behind it checks for itself.
"""

from __future__ import annotations

import logging
import threading
from collections import OrderedDict, deque
from collections.abc import Callable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from itertools import islice
from pathlib import Path
from time import monotonic

from rsched.config import ServerConfig
from rsched.core import netmounts

from . import servable

log = logging.getLogger("rsched.web")

#: Row checks at once across every request: enough to overlap the filesystem waits, whatever the
#: size of a card. A pool of its own, because a handler waiting on its rows in the pool it runs
#: on could hold every thread those rows need.
FILE_CHECK_WORKERS = 16

#: A verdict younger than this is served without a re-check: a share's files move slowly, and
#: re-checking a large card is a lot of traffic.
REFRESH_AFTER_S = 300.0

#: Past this a verdict is not served at all: after that many missed refreshes the share is not
#: answering this process, which is unknown and not the last answer.
VERDICT_MAX_AGE_S = 900.0

#: Least time between the end of one job for a run and the start of the next. A job that could
#: not check its rows leaves them unknown, which makes a refresh due at once; without this gap a
#: card left open would restart a failing job on every poll.
MIN_GAP_S = 30.0

#: Rows a background job checks at a time: verdicts land chunk by chunk, and a row that raises
#: costs only its own chunk.
CHUNK = 32

#: Runs whose verdicts are kept at once (least recently viewed evicted). A run is only checked
#: while someone has its card open, so this bounds memory, not correctness.
KEEP_RUNS = 64

#: Concurrent background jobs across all runs. Each fans its rows out over the check pool.
JOB_WORKERS = 2

RowKey = tuple[str, tuple[str, ...]]


def row_key(row: dict) -> RowKey:
    """A row's identity for its verdict: the predicate reads the path AND the bases."""
    return str(row.get("path") or ""), tuple(str(b) for b in row.get("bases") or ())


def _checked_row(row: dict, run_dir: Path, roots: Sequence[Path]) -> dict:
    return {**row, "servable": servable.servable_rel(str(row.get("path") or ""), run_dir,
                                                     roots, row.get("bases") or [])}


class FileChecks:
    """Row checks on one pool per app, at most `workers` submitted per call at a time."""

    def __init__(self, workers: int = FILE_CHECK_WORKERS) -> None:
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="rsched-files")
        self._width = workers

    def rows(self, rows: Sequence[dict], run_dir: Path, roots: Sequence[Path]) -> list[dict]:
        """A copy of each row with `servable` set, in input order: the rows come from a shared
        read model and are never written to. The first row in input order whose check raises
        raises here, and what is still queued is cancelled.

        A sliding window rather than `Executor.map`, which would submit a whole card at once.
        """
        source = iter(rows)
        pending: deque[Future[dict]] = deque()
        checked: list[dict] = []
        try:
            for row in islice(source, self._width):
                pending.append(self._pool.submit(_checked_row, row, run_dir, roots))
            while pending:
                checked.append(pending.popleft().result())
                for row in islice(source, 1):
                    pending.append(self._pool.submit(_checked_row, row, run_dir, roots))
            return checked
        finally:
            for future in pending:
                future.cancel()

    def shutdown(self, *, wait: bool = False) -> None:
        """Cancel queued checks at app shutdown, without waiting on network I/O by default."""
        self._pool.shutdown(wait=wait, cancel_futures=True)


class KeptVerdicts:
    """Per-run verdicts for rows on a share, refreshed by background jobs, one per run at once."""

    def __init__(self, checks: FileChecks) -> None:
        self._checks = checks
        self._lock = threading.Lock()
        self._kept: OrderedDict[str, dict[RowKey, tuple[bool, float]]] = OrderedDict()
        self._busy: set[str] = set()
        self._ended: dict[str, float] = {}          # run → monotonic end of its last job
        self._closed = False
        self._jobs = ThreadPoolExecutor(max_workers=JOB_WORKERS,
                                        thread_name_prefix="rsched-files-net")

    def current(self, run_dir: Path, rows: Sequence[dict]) -> tuple[list[bool | None], bool]:
        """Each row's kept verdict, or None when there is no current one, and whether a refresh
        is due (a row unknown, or a verdict older than REFRESH_AFTER_S). Memory only.
        """
        now = monotonic()
        with self._lock:
            table = self._kept.get(str(run_dir))
            if table is not None:
                self._kept.move_to_end(str(run_dir))
        out: list[bool | None] = []
        due = False
        for row in rows:
            kept = table.get(row_key(row)) if table is not None else None
            if kept is None or now - kept[1] > VERDICT_MAX_AGE_S:
                out.append(None)
                due = True
            else:
                out.append(kept[0])
                due = due or now - kept[1] > REFRESH_AFTER_S
        return out, due

    def checking(self, run_dir: Path) -> bool:
        """Whether a background job is checking this run's rows right now."""
        with self._lock:
            return str(run_dir) in self._busy

    def refresh(self, run_dir: Path, rows: Sequence[dict],
                roots: Callable[[], Sequence[Path]]) -> None:
        """Start a background check of `rows` unless one is running for this run or its last one
        ended under MIN_GAP_S ago. `roots` is called in the job, because resolving a root on a
        share is network I/O too.
        """
        key = str(run_dir)
        with self._lock:
            ended = self._ended.get(key)
            if key in self._busy or (ended is not None and monotonic() - ended < MIN_GAP_S):
                return
            self._busy.add(key)
        try:
            self._jobs.submit(self._run, run_dir, list(rows), roots)
        except RuntimeError:             # shut down: nothing will check, so nothing is busy
            with self._lock:
                self._busy.discard(key)

    def _run(self, run_dir: Path, rows: list[dict], roots: Callable[[], Sequence[Path]]) -> None:
        key = str(run_dir)
        try:
            full = tuple(roots())
            for start in range(0, len(rows), CHUNK):
                if self._closed:          # app shutdown: the check pool takes no more work
                    break
                chunk = rows[start:start + CHUNK]
                try:
                    checked = self._checks.rows(chunk, run_dir, full)
                except Exception:
                    log.exception("files card: checking %d rows of %s raised", len(chunk), key)
                    self._forget(key, chunk)
                    continue
                self._keep(key, [(row_key(r), bool(r["servable"])) for r in checked])
        except Exception:
            log.exception("files card: resolving the roots of %s raised", key)
        finally:
            with self._lock:
                self._busy.discard(key)
                self._ended[key] = monotonic()
                while len(self._ended) > KEEP_RUNS:
                    self._ended.pop(next(iter(self._ended)))

    def _keep(self, key: str, verdicts: list[tuple[RowKey, bool]]) -> None:
        now = monotonic()
        with self._lock:
            table = self._kept.setdefault(key, {})
            self._kept.move_to_end(key)
            for rk, verdict in verdicts:
                table[rk] = (verdict, now)
            while len(self._kept) > KEEP_RUNS:
                self._kept.popitem(last=False)

    def _forget(self, key: str, rows: Sequence[dict]) -> None:
        """A chunk whose check raised told us nothing: its rows go back to unknown."""
        with self._lock:
            table = self._kept.get(key)
            if table is None:
                return
            for row in rows:
                table.pop(row_key(row), None)

    def shutdown(self) -> None:
        """Cancel queued jobs at app shutdown; a running one stops at its next chunk."""
        self._closed = True
        self._jobs.shutdown(wait=False, cancel_futures=True)


def files_card(rows: Sequence[dict], run_dir: Path, *, server: ServerConfig, checks: FileChecks,
               kept: KeptVerdicts) -> tuple[list[dict], bool]:
    """The rows with `servable` set, in the order given, and whether a job is still checking rows
    that are unknown.

    An absolute path on a share is not touched here; every other row is checked now against the
    local roots. A relative row that fails there can still lie in a granted root on a share, so
    its answer is the kept one too.
    """
    routine_dir = run_dir.parent.parent
    mounts = netmounts.network_mounts()

    def on_share(p: Path) -> bool:
        return netmounts.on_network(p, mounts)

    paths = [str(row.get("path") or "") for row in rows]
    remote = [bool(p) and Path(p).is_absolute() and on_share(Path(p)) for p in paths]
    shared_root = any(on_share(root) for root in servable.granted_roots(server, routine_dir))
    fresh = iter(checks.rows([row for row, far in zip(rows, remote, strict=True) if not far],
                             run_dir, servable.roots_for_run(server, run_dir, routine_dir,
                                                             skip=on_share)))
    checked: list[dict] = []
    later: list[int] = []
    for i, (row, far) in enumerate(zip(rows, remote, strict=True)):
        mine = {**row, "servable": None} if far else next(fresh)
        if far or (shared_root and not mine["servable"] and not Path(paths[i]).is_absolute()):
            later.append(i)
        checked.append(mine)
    if not later:
        return checked, False
    wanted = [rows[i] for i in later]
    verdicts, due = kept.current(run_dir, wanted)
    for i, verdict in zip(later, verdicts, strict=True):
        checked[i]["servable"] = verdict
    if due:
        kept.refresh(run_dir, wanted, lambda: servable.roots_for_run(server, run_dir, routine_dir))
    return checked, kept.checking(run_dir) and None in verdicts
