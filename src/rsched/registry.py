"""Derived routine catalog + run index — the filesystem is the source of truth.

scan() reads ~/routines/*/routine.yaml (never executes anything); the run index is rebuilt
from runs/ directories. No database, no cache files: a routine dropped into the directory
appears on the next rescan, one deleted disappears. Parsing is memoized per file behind a
stat() check (see the memo block below) — freshness is re-decided from the filesystem on
every lookup, so the memo can never serve state the disk no longer holds.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path

from . import pidident
from .config import RoutineConfig, ServerConfig, load_routine
from .engine.inbox import open_questions
from .ids import is_slug
from .paths import read_json
from .readmodels.memo import fingerprint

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
    pid_started: float | None = None   # which PROCESS that pid is (rsched/pidident.py)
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
    # What a PERSON asked of this run, as status.json carries it (engine/goals.py): one record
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


@dataclass
class RoutineInfo:
    """A routine plus its recent runs and open questions — one catalog entry, rebuilt
    from the filesystem on every rescan (no cache files, no database; the parses behind it
    are stat-validated memos, see below).
    """

    cfg: RoutineConfig
    problems: list[str]
    runs: list[RunInfo]                  # newest first
    open_questions: list[dict]
    # RETIRED: the routine reached its finish line, so it is finished for good
    # (engine/finishline.py). Derived, never written — the scheduler builds no fire table entry
    # for it and lane chains skip it; editing the finish line brings it straight back. Distinct
    # from `cfg.enabled`, which stays the user's switch: a retired routine is DONE, a disabled one
    # was switched off. See engine/goalreached.py.
    retired: bool = False

    @property
    def slug(self) -> str:
        return self.cfg.slug

    @property
    def fireable(self) -> bool:
        """May the daemon start a run of this routine at all? ONE predicate for every fire
        path — schedule, lane chain, event trigger, one-shot.

        Two different "no"s: `enabled` is the user's switch, `retired` is the routine's own
        finish line being reached. `retired` used to be honoured by the schedule and the lane chain
        alone, so a routine the system calls DONE still fired on an event trigger or an earlier
        run's `schedule_run` — spending a run re-asserting a met goal and re-filing the
        retirement proposal that is already waiting on the Decisions page.
        """
        return self.cfg.enabled and not self.retired

    @property
    def last_run(self) -> RunInfo | None:
        return self.runs[0] if self.runs else None

    @property
    def active_run(self) -> RunInfo | None:
        r = self.last_run
        return r if r and r.state in ACTIVE_STATES else None


# Stat-validated memos: scan() runs on every web request and scheduler tick, yet most of what
# it parses (terminal runs, an unchanged routine.yaml) never changes between calls. Each entry
# is keyed on the (inode, mtime_ns, size) of the files behind it and reused only while that
# fingerprint still matches — a stat() per lookup, so the filesystem stays the source of truth
# and there is no invalidation protocol to get wrong. atomic_write renames a fresh tmp file
# into place (new inode), so every cross-process rewrite is caught even inside one mtime tick.
# Callers get COPIES, never the cached objects. scan() prunes entries for dirs gone from disk.
_run_memo: dict[str, tuple[tuple, RunInfo]] = {}
_cfg_memo: dict[str, tuple[tuple, tuple[RoutineConfig | None, list[str]]]] = {}
_questions_memo: dict[str, tuple[tuple, list[dict]]] = {}
_retired_memo: dict[str, tuple[tuple, bool]] = {}


def _prune(memo: dict, home: Path, visited: set[str]) -> None:
    """Drop the entries of directories this walk of `home` no longer found.

    The memos are shared by every thread that scans or reads (the scheduler, the web's
    worker threads), and the filter below runs Python bytecode between dict steps — a
    concurrent insert made iterating the live dict raise "dictionary changed size during
    iteration". So the keys are SNAPSHOT in one C-level call first, and a key another prune
    already removed is not an error.
    """
    prefix = f"{home}/"
    for key in [k for k in list(memo.keys()) if k.startswith(prefix) and k not in visited]:
        memo.pop(key, None)


def read_run(run_dir: Path, slug: str) -> RunInfo:
    fp = fingerprint([run_dir / "status.json", run_dir / "result.md"])
    hit = _run_memo.get(str(run_dir))
    if hit is not None and hit[0] == fp:
        return _copy_run(hit[1])
    info = _read_run_fresh(run_dir, slug)
    _run_memo[str(run_dir)] = (fp, info)
    return _copy_run(info)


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
    runs_dir = routine_dir / "runs"
    if not runs_dir.is_dir():
        return []
    dirs = sorted((d for d in runs_dir.iterdir() if d.is_dir()), key=lambda d: d.name, reverse=True)
    return [read_run(d, slug) for d in dirs]


def scan(server: ServerConfig, home: Path | None = None) -> dict[str, RoutineInfo]:
    """Catalog one home. Default: routines_home; pass server.conversations_home to catalog
    conversations — same dir shape, same RoutineInfo, different world (no schedule).
    """
    home = home or server.routines_home
    catalog: dict[str, RoutineInfo] = {}
    if not home.is_dir():
        return catalog
    visited: set[str] = set()
    for d in sorted(home.iterdir()):
        if not d.is_dir() or d.name.startswith("."):
            continue
        if not (d / "routine.yaml").exists():
            continue
        visited.add(str(d))
        entry = _entry(d)
        catalog[entry.slug] = entry
    _prune(_cfg_memo, home, visited)
    _prune(_questions_memo, home, visited)
    _prune(_retired_memo, home, visited)
    _prune(_run_memo, home,
           {str(r.dir) for info in catalog.values() for r in info.runs})
    return catalog


def info(server: ServerConfig, home: Path, slug: str) -> RoutineInfo | None:
    """ONE routine's RoutineInfo, off the same four memos `scan` uses — or None when this
    home holds no such routine/conversation. Exactly what `scan(server, home).get(slug)`
    answers, without walking the home to answer it.

    Every per-slug web route wants this and had to scan a whole home for it: ~35 directories
    walked, four memo lookups each, on every `/routines/{slug}/*` request. The conversation
    side was worse — it rebuilt a RoutineInfo by hand, which bypassed all four memos AND
    passed `open_questions=[]`, so a conversation's deferred questions read as none wherever
    that path was taken.

    A routine's addressable name is its DIRECTORY, which is the one-lookup fast path — taken
    only for a well-formed slug, because `home / slug` is a path join and the argument comes
    from a URL segment, while `scan` builds every path itself and can be handed anything. A
    routine.yaml whose `slug` disagrees with its directory is a reported problem, not a
    refusal, and `scan` keys such a routine by the name in the FILE — so a requested name the
    directory does not answer to falls back to the full walk rather than 404ing on a routine
    the catalog can see.

    Nothing is pruned here: pruning is `scan`'s job, because only a whole-home walk knows
    which memo entries belong to directories that are gone.
    """
    d = home / slug
    if is_slug(slug) and (d / "routine.yaml").exists():
        entry = _entry(d)
        if entry.slug == slug:
            return entry
    return scan(server, home).get(slug)


def _entry(d: Path) -> RoutineInfo:
    """One routine directory as a catalog entry, off the four memos. `scan` and `info` both
    build through here, so what an unloadable routine.yaml reads as cannot differ between the
    whole-home walk and the one-directory lookup.
    """
    cfg, problems = load_config(d)
    if cfg is None:
        cfg = RoutineConfig(slug=d.name, dir=d, enabled=False)
        problems = [*problems, "unloadable routine.yaml — treated as disabled"]
    return RoutineInfo(cfg=cfg, problems=problems, runs=run_index(d, cfg.slug),
                       open_questions=_open_questions_memo(d), retired=_retired_from_goal(d))


def load_config(d: Path) -> tuple[RoutineConfig | None, list[str]]:
    """`load_routine(d)`, re-read only when a file it reads changed — what every REQUEST path
    should call. A fresh load resolves each fs root to report one that links into a credential
    store, and a root on a network share takes 0.4-1.4 s to resolve: a route that
    loaded on every call paid that on every call. The value is a private deep copy.
    """
    # Every file `load_routine` reads has to be in the key, or the memo serves an answer the
    # disk no longer gives. Config AND tuning feed the parsed RoutineConfig — tuning because a
    # slider move (or the improver re-levelling deliberation) changes the config without
    # touching routine.yaml — and main.md's EXISTENCE is one of the problems it reports: a
    # recipe written after the first scan kept reading "no main.md" until something else moved.
    fp = fingerprint([d / "routine.yaml", d / "tuning.yaml", d / "main.md"])
    hit = _cfg_memo.get(str(d))
    if hit is None or hit[0] != fp:
        hit = (fp, load_routine(d))
        _cfg_memo[str(d)] = hit
    cfg, problems = hit[1]
    return (cfg.model_copy(deep=True) if cfg is not None else None), list(problems)


def _retired_from_goal(d: Path) -> bool:
    # keyed on the finish line AND the date: the document is written by the web (an edit) and
    # the engine's accounting (a finish); a date outcome or the `until` date is reached by
    # the calendar with no write at all
    from .engine import finishline

    today = finishline.today()
    fp = (fingerprint([finishline.path(d)]), today)
    hit = _retired_memo.get(str(d))
    if hit is None or hit[0] != fp:
        hit = (fp, finishline.goal_reached(d, today))
        _retired_memo[str(d)] = hit
    return hit[1]


def _open_questions_memo(d: Path) -> list[dict]:
    # keyed on BOTH dirs: a new/rewritten question touches questions/pending, an answer
    # (which flips a question's `answered` flag) lands in inbox/ — either changes the result.
    fp = fingerprint([d / "questions" / "pending", d / "inbox"])
    hit = _questions_memo.get(str(d))
    if hit is None or hit[0] != fp:
        hit = (fp, open_questions(d))
        _questions_memo[str(d)] = hit
    return copy.deepcopy(hit[1])


HOME_KINDS = ("routines", "conversations", "background")


def all_homes(server: ServerConfig) -> tuple[Path, Path, Path]:
    """The three run homes, in resolution order — every cross-home probe iterates THIS
    tuple (drifted inline copies once disagreed on which homes exist).
    """
    return (server.routines_home, server.conversations_home, server.background_home)


def homes_fingerprint(server: ServerConfig) -> str:
    """The three run homes as ONE stable, human-readable string.

    This is the SPAWN CONTRACT between the daemon and the `engine-run` subprocess it starts
    (F394). The child is a fresh interpreter that inherits none of the parent's config, so
    it is told which config file to load AND which homes that file must resolve to; it
    refuses the run when the two disagree, rather than quietly working somewhere else.
    """
    return " ".join(f"{kind}={path}"
                    for kind, path in zip(HOME_KINDS, all_homes(server), strict=True))


def parse_run_ts(ts: str) -> datetime | None:
    """Parse a run-ts back to an aware datetime. Run-ts is ALWAYS UTC (see ids.run_ts), so it
    is read as UTC regardless of the routine's display tz — every comparison is by absolute
    instant.
    """
    try:
        return datetime.strptime(ts, "%Y%m%d-%H%M%S").replace(tzinfo=UTC)
    except ValueError:
        return None
