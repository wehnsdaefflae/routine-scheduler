"""A routine's health bucketed by RECIPE VERSION: every run is attributed to the recipe version
that produced it, so a recipe change that quietly degrades a routine shows up as numbers. The
newest version is judged against the runs before it and the last runs against the ones before
them (`regression.py`); both flag only.

Read from the durable usage stream joined with the routine dir's recipe-commit series. A record
without a `recipe_commit` stamp is attributed BY DATE — the newest recipe commit not after the
run — and reported `inferred`. RUNS are bucketed, never legs: every figure here counts runs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from rsched.config import ServerConfig
from rsched.core import memo
from rsched.core.stamps import instant
from rsched.fleet.incarnations import live_runs
from rsched.health.reads import budget_endings
from rsched.library.recipe_versions import recipe_log
from rsched.runs.usage_stream import reading, usage_runs

from . import health_cautions, overhead_reading
from .regression import median, readings, recent_trend, regression_flag

#: `recipe_log` depth for bucketing — far beyond any real routine's recipe-change count.
_LOG_LIMIT = 500
_STATUSES = ("ok", "partial", "failed", "aborted")


def _stream_runs(server: ServerConfig, slug: str) -> list[dict]:
    """This routine's depth-0 runs, legs folded, in chronological order of their first leg — the
    routine's OWN: an archived routine that held the slug before it is another routine.
    """
    return live_runs(server.routines_home,
                     [rec for rec in usage_runs(server.routines_home) if not rec.get("depth")],
                     slug)


@dataclass
class _Bucket:
    """The runs one recipe version produced, gathered and then read as one row."""

    version: dict
    current: bool = False
    tally: dict[str, int] = field(default_factory=lambda: dict.fromkeys(_STATUSES, 0))
    turns: list[float] = field(default_factory=list)
    volume: list[float] = field(default_factory=list)
    overhead: list[float] = field(default_factory=list)
    asks_deferred: int = 0
    inferred_runs: int = 0
    first_ts: str = ""
    last_ts: str = ""

    @property
    def runs(self) -> int:
        return sum(self.tally.values())

    def add(self, rec: dict, *, inferred: bool) -> None:
        """Count one run; `inferred` marks a run attributed to this version by date."""
        status = str(rec.get("status") or "")
        self.tally[status if status in _STATUSES else "failed"] += 1
        self.turns.append(reading(rec.get("turns")) or 0)
        self.volume.extend(readings([rec], "volume"))
        # admitted by the invariant's OWN rule, so "did this version spend its runs on the
        # task?" is the question the fleet bar asks, read per version
        if (share := overhead_reading.measured_share(rec)) is not None:
            self.overhead.append(share)
        self.asks_deferred += int(rec.get("asks_deferred") or 0)
        self.inferred_runs += 1 if inferred else 0
        ts = str(rec.get("ts") or "")
        self.first_ts = self.first_ts or ts
        self.last_ts = ts

    def row(self) -> dict:
        """The bucket as served. `overhead_median` is None, never 0, for a version whose runs
        were unmeasured or too short to judge: 0 would read as the best possible figure.
        `volume_median` IS 0 with no reading, so `volume_runs` says how many it rests on.
        """
        runs = self.runs
        return {**self.version, "current": self.current, "runs": runs, **self.tally,
                "fail_rate": round(1 - self.tally["ok"] / runs, 3) if runs else None,
                "turns_median": median(self.turns), "volume_median": median(self.volume),
                "volume_runs": len(self.volume),
                "asks_deferred": self.asks_deferred, "inferred_runs": self.inferred_runs,
                "first_ts": self.first_ts, "last_ts": self.last_ts,
                "overhead_median": round(median(self.overhead), 3) if self.overhead else None,
                "overhead_runs": len(self.overhead)}


def _assign(rec: dict, dated: list[tuple[datetime | None, str]]) -> tuple[str | None, bool]:
    """(version commit, inferred?) for one record. Exact when the record carries the engine's
    `recipe_commit` stamp; date-mapped (newest version not after the run) otherwise; None when
    there are no versions at all. `dated` is the version series newest first, each commit beside
    its date as an instant.
    """
    stamped = rec.get("recipe_commit")
    if stamped:
        return str(stamped), False
    if not dated:
        return None, False
    ts = instant(rec.get("ts"))
    if ts is not None:
        for when, commit in dated:
            if when is not None and when <= ts:
                return commit, True
    return dated[-1][1], True   # predates every known version → the oldest


def routine_health(server: ServerConfig, routine_dir: Path, slug: str) -> dict:
    """The health payload of a routine's development view: one bucket per recipe version that
    has runs (plus the current version even when unproven), newest first; `regression`, the
    newest recipe change judged; `trend`, the same judgement keyed on time; `endings`, how its
    partial finishes ended; and `cautions`, what the between-turn feed has been doing.

    A conversation or other unversioned dir degrades to a single `untracked` bucket and still
    gets a `trend`, which needs no versions. `overhead_threshold` is the fleet bar each bucket's
    `overhead_median` is read against, SERVED so the view holds no second copy of it.
    """
    by_version = _by_version(server, routine_dir, slug)
    return {"slug": slug,
            "versions": by_version["versions"],
            "untracked": by_version["untracked"],
            "regression": by_version["regression"],
            "trend": recent_trend(by_version["records"]),
            "endings": budget_endings(server, slug),
            "cautions": health_cautions.cautions(server, routine_dir),
            "overhead_threshold": overhead_reading.THRESHOLD,
            "tracked": by_version["tracked"]}


def recipe_regression(server: ServerConfig, routine_dir: Path, slug: str) -> dict:
    """The version-keyed evaluation of the newest recipe change, alone — for a reader that wants
    the one flag without paying for the cautions and the health stream.
    """
    return _by_version(server, routine_dir, slug)["regression"]


def _by_version(server: ServerConfig, routine_dir: Path, slug: str) -> dict:
    """The runs bucketed by the recipe version that produced them, and the regression of the
    newest version against the runs just before it.
    """
    # one `git log` subprocess, cached against the repo's reflog, which every commit appends to
    versions = memo.memoized(f"recipe-log:{routine_dir}",
                             [routine_dir / ".git" / "logs" / "HEAD"],
                             lambda: recipe_log(routine_dir, limit=_LOG_LIMIT))
    records = _stream_runs(server, slug)

    buckets = {v["commit"]: _Bucket(v, current=i == 0) for i, v in enumerate(versions)}
    untracked = _Bucket({"commit": None, "short": "", "date": "", "subject": ""})
    ordered: list[tuple[dict, str | None]] = []   # (record, bucket key) in run order
    dated = [(instant(v["date"]), v["commit"]) for v in versions]
    for rec in records:
        commit, inferred = _assign(rec, dated)
        if commit is not None and commit not in buckets:
            # stamped with a commit outside the log window (or rewritten history): still a real
            # version, so it gets its own bucket and nothing is silently lost
            buckets[commit] = _Bucket({"commit": commit, "short": commit[:9], "date": "",
                                       "subject": "(not in the recipe log)"})
        (buckets[commit] if commit is not None else untracked).add(rec, inferred=inferred)
        ordered.append((rec, commit))

    # the runs under the newest version against the runs immediately before them
    regression: dict = {"evaluated": False, "flagged": False, "reasons": []}
    if versions:
        newest = versions[0]["commit"]
        idx = [i for i, (_, c) in enumerate(ordered) if c == newest]
        if idx:
            after = [ordered[i][0] for i in idx]
            before = [r for r, c in ordered[:idx[0]] if c != newest]
            regression = {**regression_flag(before, after),
                          "commit": newest, "short": versions[0]["short"],
                          "subject": versions[0]["subject"]}

    return {"versions": [b.row() for b in buckets.values() if b.runs or b.current],
            "untracked": untracked.row() if untracked.runs else None,
            "regression": regression, "records": records, "tracked": bool(versions)}
