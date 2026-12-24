"""One ROUTINE's runs as read off disk — the run-state vocabulary, `RunInfo`, and the index.

Split out of `registry.py`, which answers a different question. That module catalogs the
routine DIRECTORIES of a home — what is installed, how each one's `routine.yaml` parses, what
it has been asked. This one reads the `runs/` tree underneath a single routine: one
`status.json` and `result.md` per run dir, memoized per run. The two are read and changed
separately (a new config field touches nothing here; a new status.json field touches nothing
there), and the split is what lets the catalog be built WITHOUT the index — see
`registry.RoutineInfo.runs`, which is why F1049 exists.

The cost that forced the seam: building the index eagerly made every catalog entry pay for a
whole `runs/` tree — two stats and a deep copy per run dir — including for the routes that read
no run at all. `/api/status`, which every console page polls, is one of those, and on a home
with hundreds of run dirs that was the larger half of its time. What a caller that DOES want
the runs pays is unchanged; it simply pays when it asks.
"""

from __future__ import annotations

import copy
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path

from rsched.core import pidident
from rsched.core.memo import fingerprint, stat_memoized
from rsched.core.paths import read_json

# THE run-state vocabulary (status.json `state`) — every consumer (live tail, clarify flow, detached
# manager, retention) imports these rather than inlining its own tuple.
TERMINAL_STATES = ("finished", "failed", "aborted")   # past these a run never changes again
ACTIVE_STATES = ("queued", "starting", "running", "waiting_user", "paused")


@dataclass
class RunInfo:
    """One run as read off disk (`runs/<ts>/status.json`) — the registry never asks the
    engine process; the filesystem is the interface.
    """

    run_id: str
    ts: str
    dir: Path
    state: str = "unknown"       # running | waiting_user | paused | finished | failed | aborted
    outcome: str | None = None   # finish outcome (ok|partial|failed|aborted) — partial is
                                 # invisible in `state` (folded into finished); None while live
    summary: str = ""
    pid: int | None = None
    pid_started: float | None = None   # which PROCESS that pid is (rsched/core/pidident.py)
    turn: int = 0
    usage: dict = field(default_factory=dict)
    question: dict | None = None
    updated: str = ""
    model: str = ""              # the engine's resolved "<endpoint>/<model>" for this run
    elapsed_s: int | None = None   # active wall-clock (final write = the run's duration)
    # A conversation REPLY's own `final` (the finish action's field): True = delivered and done,
    # False = handed back with goals open, None = never declared (every routine run). A resumed
    # leg rewrites status.json, so what stands here is always the NEWEST reply's declaration.
    final: bool | None = None
    deliverables: list[dict] = field(default_factory=list)   # engine/deliverables.collect
    # What a PERSON asked of this run, as status.json carries it (engine/goals/goals.py): one record
    # per goal — `id`, `text`, the `quote` it came from, `status`, and a met goal's `evidence`
    # with any `disputed` objection. Read here beside `final` because the two answer one
    # question together: what was asked, and whether the newest reply delivered it.
    goals: list = field(default_factory=list)
    # status.json's `budgets` block as written (engine/turnwindow.status_budgets): what makes
    # `turn` legible — the resume base turn and the window's ceiling it is counted against.
    budgets: dict = field(default_factory=dict)

    @property
    def base_turn(self) -> int:
        """The turn a resume re-based this run's budget window at; 0 = never resumed."""
        return int(self.budgets.get("base_turn") or 0)

    @property
    def max_turns(self) -> int:
        """This run's per-WINDOW turn ceiling as the run itself recorded it; 0 = unrecorded
        (a run finished before the field existed), which reads as "no window to show".
        """
        return int(self.budgets.get("max_turns") or 0)


#: Stat-validated per-run memo, keyed on the run DIR. Same discipline as the registry's three
#: (see its block): the entry is reused only while `status.json` + `result.md` still fingerprint
#: the same, callers get copies, and entries for dirs gone from disk are pruned below.
_run_memo: dict[str, tuple[tuple, RunInfo]] = {}


def prune(home: Path, visited: set[str]) -> None:
    """Drop the run entries of routine directories a walk of `home` no longer found.

    Keyed on the ROUTINE dir rather than the run dir, which is what makes the index lazy
    possible: the catalog's walk knows which routines vanished without reading a single run.
    A live routine's own stale run dirs are pruned by `run_index` as it lists them, where the
    listing is already in hand.

    The keys are SNAPSHOT in one C-level call first and a key another prune already removed is
    not an error — the memo is shared by every thread that scans or reads (the scheduler, the
    web's worker threads) and the filter below runs Python bytecode between dict steps, which
    once made iterating the live dict raise "dictionary changed size during iteration".
    """
    prefix = f"{home}/"
    for key in list(_run_memo.keys()):
        if not key.startswith(prefix):
            continue
        routine_dir = key.split("/runs/", 1)[0]
        if routine_dir not in visited:
            _run_memo.pop(key, None)


def read_run(run_dir: Path, slug: str) -> RunInfo:
    fp = fingerprint([run_dir / "status.json", run_dir / "result.md"])
    return _copy_run(stat_memoized("run", _run_memo, str(run_dir), fp,
                                  lambda: _read_run_fresh(run_dir, slug)))


def _copy_run(info: RunInfo) -> RunInfo:
    return replace(info, usage=dict(info.usage), question=copy.deepcopy(info.question),
                   goals=copy.deepcopy(info.goals), budgets=dict(info.budgets),
                   deliverables=copy.deepcopy(info.deliverables))


def _read_run_fresh(run_dir: Path, slug: str) -> RunInfo:
    info = RunInfo(run_id=f"{slug}:{run_dir.name}", ts=run_dir.name, dir=run_dir)
    st = read_json(run_dir / "status.json")
    if isinstance(st, dict):
        info.state = st.get("state", "unknown")
        info.outcome = st.get("outcome")
        info.pid = st.get("pid")
        info.pid_started = pidident.recorded_start(st)
        info.model = str(st.get("model") or "")
        info.turn = int(st.get("turn") or 0)
        info.usage = st.get("usage") or {}
        info.question = st.get("question")
        info.updated = st.get("updated", "")
        f = st.get("final")
        info.final = f if isinstance(f, bool) else None
        g = st.get("goals")
        info.goals = [r for r in g if isinstance(r, dict)] if isinstance(g, list) else []
        b = st.get("budgets")
        info.budgets = b if isinstance(b, dict) else {}
        d = st.get("deliverables")
        info.deliverables = [r for r in d if isinstance(r, dict)] if isinstance(d, list) else []
        if st.get("elapsed_s") is not None:
            info.elapsed_s = int(st["elapsed_s"])
    result = run_dir / "result.md"
    if result.exists():
        try:
            info.summary = result.read_text(encoding="utf-8").strip()
        except OSError:
            pass
    return info


def run_index(routine_dir: Path, slug: str) -> list[RunInfo]:
    """One routine's runs, newest first. Prunes its own memo entries for run dirs that are
    gone — the listing needed to notice is the one this call already makes.
    """
    runs_dir = routine_dir / "runs"
    if not runs_dir.is_dir():
        return []
    dirs = sorted((d for d in runs_dir.iterdir() if d.is_dir()), key=lambda d: d.name, reverse=True)
    live = {str(d) for d in dirs}
    prefix = f"{runs_dir}/"
    for key in list(_run_memo.keys()):
        if key.startswith(prefix) and key not in live:
            _run_memo.pop(key, None)
    return [read_run(d, slug) for d in dirs]


def newest_run(routine_dir: Path, slug: str) -> RunInfo | None:
    """One routine's NEWEST run, read without reading the others — or None if it has none.

    Run dirs are named by run-ts, so the newest is the last name in sorted order and no run
    has to be read to find it. Most consumers of a catalog entry want exactly this one run
    (`last_run`, `active_run`: the routine cards, the detached manager, the conversation
    surfaces, and `/api/questions`, which asks every routine whether its live run is holding a
    blocking question) and used to pay the whole index for it — 732 run reads on this instance
    for 33 answers (F1049).
    """
    runs_dir = routine_dir / "runs"
    try:
        newest = max((d for d in runs_dir.iterdir() if d.is_dir()), key=lambda d: d.name,
                     default=None)
    except OSError:
        return None
    return read_run(newest, slug) if newest is not None else None


def runs_newest_first(routine_dir: Path, slug: str) -> Iterator[RunInfo]:
    """One routine's runs, newest first, each READ as it is yielded.

    For a caller that scans from the newest until something answers and then stops — the
    Messages page wants each routine's newest run that actually carries a finish summary, which
    is usually the first or second. Taking the whole index to find it read every run's
    `status.json` AND `result.md`, and the summaries are the larger half of that: a `result.md`
    is prose, where a `status.json` is a small record.

    The listing is made once; only the reads are deferred. A caller that consumes the whole
    iterator pays exactly what `run_index` costs, so there is no reason for both to walk.
    """
    runs_dir = routine_dir / "runs"
    try:
        dirs = sorted((d for d in runs_dir.iterdir() if d.is_dir()),
                      key=lambda d: d.name, reverse=True)
    except OSError:
        return
    for d in dirs:
        yield read_run(d, slug)


def run_at(routine_dir: Path, slug: str, ts: str) -> RunInfo | None:
    """ONE run of a routine by its run-ts, or None when that dir is gone.

    For a caller that holds the ts it wants — a deferred question carries the run-ts it was
    filed from, and `/api/questions` links each one back to that run. It used to build a
    ts→run map of the WHOLE index to answer a handful of such lookups per home: 732 run reads
    on this instance for ~12 answers (F1049).

    `ts` reaches this from a stored record, so it is validated as a run-ts before being joined
    onto a path rather than trusted — the same reason `registry.info` checks its slug.
    """
    if parse_run_ts(ts) is None:
        return None
    run_dir = routine_dir / "runs" / ts
    return read_run(run_dir, slug) if run_dir.is_dir() else None


def parse_run_ts(ts: str) -> datetime | None:
    """Parse a run-ts back to an aware datetime. Run-ts is ALWAYS UTC (see ids.run_ts), so it
    is read as UTC regardless of the routine's display tz — every comparison is by absolute
    instant.
    """
    try:
        return datetime.strptime(ts, "%Y%m%d-%H%M%S").replace(tzinfo=UTC)
    except ValueError:
        return None
