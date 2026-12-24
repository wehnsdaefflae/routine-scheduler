"""The derived CATALOG: the routines of a home and each routine's runs, read off disk.

The filesystem is the source of truth — no database, no cache files. `scan` reads
`<home>/*/routine.yaml`; a routine's runs are one `status.json` and `result.md` per `runs/<ts>/`
and are read on FIRST ACCESS, so an entry costs no run read until something asks for one. Every
parse is memoized behind a stat fingerprint of the files it read: freshness is re-decided on
each lookup, callers get copies, and a memo entry is dropped when its directory is gone.
"""

from __future__ import annotations

import copy
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path

from rsched.config import RoutineConfig, ServerConfig, load_routine
from rsched.core import pidident
from rsched.core.ids import is_slug
from rsched.core.memo import copy_value, fingerprint, stat_memoized
from rsched.core.paths import read_json
from rsched.messages.questions import open_questions

from . import finishline

#: THE run-state vocabulary (status.json `state`), imported by every consumer.
TERMINAL_STATES = ("finished", "failed", "aborted")   # past these a run never changes again
ACTIVE_STATES = ("queued", "starting", "running", "waiting_user", "paused")

HOME_KINDS = ("routines", "conversations", "background")


# ---- one routine's runs --------------------------------------------------------------------


@dataclass
class RunInfo:
    """One run as read off disk (`runs/<ts>/status.json`): the filesystem is the interface, the
    engine process is never asked.
    """

    run_id: str
    ts: str
    dir: Path
    state: str = "unknown"       # running | waiting_user | paused | finished | failed | aborted
    #: The finish outcome (ok|partial|failed|aborted). `partial` is invisible in `state`, which
    #: folds it into finished; None while live.
    outcome: str | None = None
    summary: str = ""
    pid: int | None = None
    pid_started: float | None = None   # which PROCESS that pid is (core/pidident.py)
    turn: int = 0
    usage: dict = field(default_factory=dict)
    question: dict | None = None
    updated: str = ""
    model: str = ""              # the engine's resolved "<endpoint>/<model>" for this run
    elapsed_s: int | None = None   # active wall-clock (final write = the run's duration)
    #: A conversation REPLY's own `final`: True = delivered and done, False = handed back with
    #: goals open, None = never declared (every routine run). Always the NEWEST reply's.
    final: bool | None = None
    deliverables: list[dict] = field(default_factory=list)
    #: What a person asked of this run: one record per goal (`id`, `text`, `quote`, `status`,
    #: a met goal's `evidence` and any `disputed` objection).
    goals: list = field(default_factory=list)
    #: status.json's `budgets` block as written: the resume base turn and the window's ceiling,
    #: which make `turn` legible.
    budgets: dict = field(default_factory=dict)

    @property
    def base_turn(self) -> int:
        """The turn a resume re-based this run's budget window at; 0 = never resumed."""
        return int(self.budgets.get("base_turn") or 0)

    @property
    def max_turns(self) -> int:
        """This run's per-WINDOW turn ceiling as the run recorded it; 0 = unrecorded, which
        reads as "no window to show".
        """
        return int(self.budgets.get("max_turns") or 0)


#: Per-run memo, keyed on the run DIR and valid while `status.json` + `result.md` fingerprint
#: the same.
_run_memo: dict[str, tuple[tuple, RunInfo]] = {}


def read_run(run_dir: Path, slug: str) -> RunInfo:
    """One run dir as a `RunInfo` — a private copy of the memoized read."""
    fp = fingerprint([run_dir / "status.json", run_dir / "result.md"])
    info = stat_memoized("run", _run_memo, str(run_dir), fp,
                         lambda: _read_run_fresh(run_dir, slug))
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


def _run_dirs(routine_dir: Path) -> list[Path]:
    """A routine's run dirs, newest first — they are named by run-ts, so no run is read to
    order them. Raises OSError when `runs/` cannot be listed.
    """
    return sorted((d for d in (routine_dir / "runs").iterdir() if d.is_dir()),
                  key=lambda d: d.name, reverse=True)


def run_index(routine_dir: Path, slug: str) -> list[RunInfo]:
    """One routine's runs, newest first. Also drops the memo entries of its run dirs that are
    gone — the listing needed to notice is the one this call already makes.
    """
    runs_dir = routine_dir / "runs"
    if not runs_dir.is_dir():
        return []
    dirs = _run_dirs(routine_dir)
    live = {str(d) for d in dirs}
    prefix = f"{runs_dir}/"
    for key in list(_run_memo.keys()):
        if key.startswith(prefix) and key not in live:
            _run_memo.pop(key, None)
    return [read_run(d, slug) for d in dirs]


def newest_run(routine_dir: Path, slug: str) -> RunInfo | None:
    """One routine's NEWEST run, read without reading the others — or None if it has none."""
    try:
        dirs = _run_dirs(routine_dir)
    except OSError:
        return None
    return read_run(dirs[0], slug) if dirs else None


def runs_newest_first(routine_dir: Path, slug: str) -> Iterator[RunInfo]:
    """One routine's runs, newest first, each READ as it is yielded — for a caller that scans
    from the newest until something answers and then stops. The listing is made once.
    """
    try:
        dirs = _run_dirs(routine_dir)
    except OSError:
        return
    for d in dirs:
        yield read_run(d, slug)


def run_at(routine_dir: Path, slug: str, ts: str) -> RunInfo | None:
    """ONE run of a routine by its run-ts, or None when that dir is gone.

    `ts` reaches this from a stored record, so it is validated as a run-ts before it is joined
    onto a path.
    """
    if parse_run_ts(ts) is None:
        return None
    run_dir = routine_dir / "runs" / ts
    return read_run(run_dir, slug) if run_dir.is_dir() else None


def parse_run_ts(ts: str) -> datetime | None:
    """A run-ts as an aware datetime, or None when it is not one. A run-ts is always UTC
    (`ids.run_ts`), whatever the routine's display zone.
    """
    try:
        return datetime.strptime(ts, "%Y%m%d-%H%M%S").replace(tzinfo=UTC)
    except ValueError:
        return None


# ---- the routines of a home ----------------------------------------------------------------


@dataclass
class RoutineInfo:
    """One catalog entry: a routine's config, what is wrong with it, its open questions, and
    its runs on demand.
    """

    cfg: RoutineConfig
    problems: list[str]
    open_questions: list[dict]
    #: The routine reached its finish line (`finishline.py`). Derived, never written: editing
    #: the finish line brings it straight back. Distinct from `cfg.enabled`, the user's switch.
    retired: bool = False
    _runs: list[RunInfo] | None = field(default=None, repr=False, compare=False)
    #: `last_run`'s own cache needs a flag beside it: None is a real answer (never ran).
    _newest: RunInfo | None = field(default=None, repr=False, compare=False)
    _newest_read: bool = field(default=False, repr=False, compare=False)

    @property
    def runs(self) -> list[RunInfo]:
        """This routine's runs, newest first — read off disk the first time it is asked for."""
        if self._runs is None:
            self._runs = run_index(self.cfg.dir, self.cfg.slug)
        return self._runs

    @property
    def slug(self) -> str:
        return self.cfg.slug

    @property
    def fireable(self) -> bool:
        """May the daemon start a run of this routine at all? ONE predicate for every fire path
        — schedule, lane chain, event trigger, one-shot — so a routine that is switched off or
        retired fires on none of them.
        """
        return self.cfg.enabled and not self.retired

    @property
    def last_run(self) -> RunInfo | None:
        """The newest run, read on its own when nothing has asked for the whole index yet.
        Once `runs` has been read it answers from that list, so the two never disagree.
        """
        if self._runs is not None:
            return self._runs[0] if self._runs else None
        if not self._newest_read:
            self._newest = newest_run(self.cfg.dir, self.cfg.slug)
            self._newest_read = True
        return self._newest

    @property
    def active_run(self) -> RunInfo | None:
        """The newest run while it is still live, else None."""
        r = self.last_run
        return r if r and r.state in ACTIVE_STATES else None


#: Per-directory memos, keyed on the routine DIR.
_cfg_memo: dict[str, tuple[tuple, tuple[RoutineConfig | None, list[str]]]] = {}
_questions_memo: dict[str, tuple[tuple, list[dict]]] = {}
_retired_memo: dict[str, tuple[tuple, bool]] = {}


def _prune(memo: dict, home: Path, visited: set[str]) -> None:
    """Drop the entries of directories this walk of `home` no longer found.

    The memos are shared by every thread that scans or reads, so the keys are SNAPSHOT before
    filtering and a key another prune already removed is not an error: iterating the live dict
    raises when a concurrent insert resizes it.
    """
    prefix = f"{home}/"
    for key in [k for k in list(memo.keys()) if k.startswith(prefix) and k not in visited]:
        memo.pop(key, None)


def _prune_runs(home: Path, visited: set[str]) -> None:
    """Drop the run entries of routine directories a walk of `home` no longer found — decided
    from the ROUTINE dir in the key, so a scan prunes without reading a run. Thread-safe the
    same way `_prune` is.
    """
    prefix = f"{home}/"
    for key in list(_run_memo.keys()):
        if key.startswith(prefix) and key.split("/runs/", 1)[0] not in visited:
            _run_memo.pop(key, None)


def scan(server: ServerConfig, home: Path | None = None) -> dict[str, RoutineInfo]:
    """Catalog one home, slug → entry. Default: `routines_home`; conversations and background
    tasks have the same dir shape and catalog the same way. Reads only — nothing is executed.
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
    _prune_runs(home, visited)
    return catalog


def info(server: ServerConfig, home: Path, slug: str) -> RoutineInfo | None:
    """ONE routine's entry, or None when `home` holds no such routine — what
    `scan(server, home).get(slug)` answers, without walking the home.

    A routine is addressed by its DIRECTORY, the one-lookup fast path, taken only for a
    well-formed slug because `slug` comes from a URL segment. `scan` keys a routine whose
    `routine.yaml` names another slug by the name in the FILE, so a name the directory does not
    answer to falls back to the full walk. Nothing is pruned here: only a whole-home walk knows
    which directories are gone.
    """
    d = home / slug
    if is_slug(slug) and (d / "routine.yaml").exists():
        entry = _entry(d)
        if entry.slug == slug:
            return entry
    return scan(server, home).get(slug)


def _entry(d: Path) -> RoutineInfo:
    """One routine directory as a catalog entry. `scan` and `info` both build through here, so
    an unloadable routine.yaml reads the same from either.
    """
    cfg, problems = load_config(d)
    if cfg is None:
        cfg = RoutineConfig(slug=d.name, dir=d, enabled=False)
        problems = [*problems, "unloadable routine.yaml — treated as disabled"]
    return RoutineInfo(cfg=cfg, problems=problems,
                       open_questions=_open_questions_memo(d), retired=_retired_from_goal(d))


def load_config(d: Path) -> tuple[RoutineConfig | None, list[str]]:
    """`load_routine(d)`, re-read only when a file it reads changed — what every REQUEST path
    calls, because a fresh load resolves each fs root and one on a network share is slow. The
    value is a private deep copy.
    """
    # Every file `load_routine` reads is in the key: tuning.yaml feeds the parsed config, and
    # main.md's EXISTENCE is one of the problems it reports.
    fp = fingerprint([d / "routine.yaml", d / "tuning.yaml", d / "main.md"])
    cfg, problems = stat_memoized("cfg", _cfg_memo, str(d), fp, lambda: load_routine(d))
    return (cfg.model_copy(deep=True) if cfg is not None else None), list(problems)


def _retired_from_goal(d: Path) -> bool:
    # keyed on the finish line AND the date: a date outcome or the `until` date is reached by
    # the calendar with no write at all
    today = finishline.today()
    fp = (fingerprint([finishline.path(d)]), today)
    return stat_memoized("retired", _retired_memo, str(d), fp,
                         lambda: finishline.goal_reached(d, today))


def _open_questions_memo(d: Path) -> list[dict]:
    # keyed on BOTH dirs: a new question touches questions/pending, and an answer, which flips
    # a question's `answered` flag, lands in inbox/
    fp = fingerprint([d / "questions" / "pending", d / "inbox"])
    return copy_value(stat_memoized("questions", _questions_memo, str(d), fp,
                                    lambda: open_questions(d)))


# ---- the homes -----------------------------------------------------------------------------


def all_homes(server: ServerConfig) -> tuple[Path, Path, Path]:
    """The three run homes, in resolution order — every cross-home probe iterates THIS tuple."""
    return (server.routines_home, server.conversations_home, server.background_home)


def homes_fingerprint(server: ServerConfig) -> str:
    """The three run homes as ONE stable, human-readable string: the spawn contract between the
    daemon and the `engine-run` process it starts, which loads its own config and refuses the
    run when that config resolves to other homes.
    """
    return " ".join(f"{kind}={path}"
                    for kind, path in zip(HOME_KINDS, all_homes(server), strict=True))
