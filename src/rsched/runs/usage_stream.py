"""The durable USAGE STREAM (`<routines_home>/.control/workflow-usage.jsonl`): its one writer,
its one parser, and its one fold from LEGS to RUNS.

A row is one finished LEG of a (sub)run, and the stream outlives the run dirs retention
removes. A resumed or continued run appends a further row under the same `run_id`: a leg's
spend fields and `compression` tally are its OWN, while `turns`, `utils`, `referrals` and
`asks_deferred` are CUMULATIVE — so anything that counts per run reads `usage_runs`, never the
raw `usage_records`. Both are parsed once per change and SHARED: treat them as immutable.
"""

from __future__ import annotations

from pathlib import Path
from typing import TypeGuard

from rsched.core import memo
from rsched.core.ids import now_iso
from rsched.core.paths import append_jsonl, read_jsonl

WORKFLOW_USAGE_FILE = "workflow-usage.jsonl"
#: The `leg` value a NARROW revise leg's row carries: the fold reads such a row as spend only.
REVISE_LEG = "revise"

#: A leg's own spend (`spend`) — summed across a run's legs. `notional_cost` may be null (no
#: completion priced); two nulls stay null.
_LEG_NUMBERS = ("tokens", "cost", "cached_in", "cache_write", "volume", "notional_cost")
#: A leg's own count maps — summed key by key across a run's legs.
_LEG_TALLIES = ("compression",)
#: The cumulative fields — the newest leg's value is the run's.
_CUMULATIVE = ("turns", "utils", "referrals", "asks_deferred")


def stream_path(routines_home: Path) -> Path:
    """Where a routines home keeps its usage stream."""
    return Path(routines_home) / ".control" / WORKFLOW_USAGE_FILE


# ---- the writer ----------------------------------------------------------------------------


def spend(usage: dict) -> dict:
    """The spend fields of one row, from a usage dict (the `Completion` usage keys).

    - `tokens` — fresh input + output: what a token BUDGET meters. It leaves the prompt cache
      out, so it is NOT a cost.
    - `cached_in`, `cache_write` — the leg's prompt-cache reads and writes.
    - `volume` — all four together, the whole context the model processed. Every RANKING of
      what a routine costs reads this (or `notional_cost`), never `tokens`.
    - `cost` — the provider's own reported figure, 0.0 on a subscription transport.
    - `notional_cost` — the leg at list price whatever transport carried it; None when no
      completion was priced.
    """
    fresh, out = int(usage.get("in") or 0), int(usage.get("out") or 0)
    cached, written = int(usage.get("cached_in") or 0), int(usage.get("cache_write") or 0)
    notional = usage.get("notional")
    return {"tokens": fresh + out, "cost": round(float(usage.get("cost") or 0.0), 6),
            "cached_in": cached, "cache_write": written,
            "volume": fresh + out + cached + written,
            "notional_cost": round(float(notional), 6) if notional is not None else None}


def log_workflow_usage(routines_home: Path, *, routine: str, run_id: str,  # noqa: PLR0913 — a flat record writer: one keyword per stream field keeps the vocabulary explicit
                       workflow: str, depth: int, status: str, turns: int, usage: dict,
                       referrals: int = 0,
                       recipe_commit: str | None = None, library_commit: str | None = None,
                       utils: dict | None = None,
                       asks_deferred: int = 0, compression: dict | None = None,
                       fingerprint: dict | None = None, quality: dict | None = None,
                       outcome: dict | None = None, leg: str = "") -> None:
    """Append one leg's row. `usage` is the leg's OWN usage, not the run's cumulative total.

    `utils` is ALWAYS written (its presence marks the row as util-counted); `library_commit`,
    `fingerprint`, `quality` and `outcome` (stored as `outcome_measures`) are a top-level run's;
    `leg` is `REVISE_LEG` on a narrow revise leg. Best-effort: an I/O error is swallowed, so
    telemetry never fails a finished run.
    """
    try:
        append_jsonl(stream_path(routines_home), {
            "ts": now_iso(),
            "routine": routine,
            "run_id": run_id,
            "workflow": workflow or "(unknown)",
            "depth": depth,
            "status": status,
            "turns": turns,
            **spend(usage),
            "referrals": referrals,
            "recipe_commit": recipe_commit,
            "library_commit": library_commit,
            "utils": utils or {},
            "asks_deferred": asks_deferred,
            "compression": compression or {},
            **({"fingerprint": fingerprint} if fingerprint else {}),
            **({"quality": quality} if quality else {}),
            **({"outcome_measures": outcome} if outcome else {}),
            **({"leg": leg} if leg else {}),
        })
    except OSError:
        pass


# ---- the parser and the fold ---------------------------------------------------------------


def usage_records(routines_home: Path) -> list[dict]:
    """All rows — one per LEG — oldest first; [] for a missing file. Unparseable lines are
    skipped.
    """
    path = stream_path(routines_home)
    return memo.memoized_shared(f"usage-stream:{path}", [path], lambda: read_jsonl(path))


def usage_runs(routines_home: Path) -> list[dict]:
    """One record per RUN — `fold_legs` over `usage_records`, memoized with it. A child's
    `<run>#sub<n>` is a run of its own.
    """
    path = stream_path(routines_home)
    return memo.memoized_shared(f"usage-runs:{path}", [path],
                                lambda: fold_legs(usage_records(routines_home)))


def _is_number(value: object) -> TypeGuard[float]:
    """The stream's one definition of a number: an int or a float, never a bool."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _number(value: object) -> float:
    """A stream number for SUMMING: an unusable value adds nothing."""
    return value if _is_number(value) else 0


def reading(value: object) -> float | None:
    """One stream number as a READING: a usable float, or None for no reading at all.

    For a reader that averages or medians a field, where the 0 a sum would use is itself a
    reading: one malformed row must be skipped, not drag the median.
    """
    return float(value) if _is_number(value) else None


def _add_tallies(older: object, newer: object) -> dict:
    out: dict = {}
    for tally in (older, newer):
        for key, value in (tally.items() if isinstance(tally, dict) else ()):
            out[key] = _number(out.get(key)) + _number(value)
    return out


def fold_legs(records: list[dict]) -> list[dict]:
    """One record per RUN, not per leg — the unit every per-run count assumes it has.

    Keeps the NEWEST leg (its cumulative fields, `status` and `ts` are how the run ended) and
    SUMS the per-leg ones — except a narrow revise leg's row, which adds its spend and counters
    and changes nothing else. Order is by first appearance, because callers slice by recency.
    The fold never raises: it sits behind a memo every reader shares, so a malformed number
    counts as nothing and a run with one leg keeps its raw values for the reader to judge.
    """
    folded: dict[str, dict] = {}
    for rec in records:
        key = str(rec.get("run_id") or id(rec))
        prev = folded.get(key)
        if prev is None:
            folded[key] = dict(rec)
            continue
        merged = dict(rec)
        if rec.get("leg") == REVISE_LEG:
            # A narrow revise leg did no task: read as a fresh verdict, its row would hide the
            # task leg's status, quality and outcome reading behind an edit.
            merged = {**prev, **{f: rec[f] for f in _CUMULATIVE if f in rec}}
        for field in _LEG_NUMBERS:
            if field not in prev and field not in rec:
                continue
            if prev.get(field) is None and rec.get(field) is None:
                merged[field] = None
                continue
            merged[field] = _number(prev.get(field)) + _number(rec.get(field))
        for field in _LEG_TALLIES:
            if isinstance(prev.get(field), dict) or isinstance(rec.get(field), dict):
                merged[field] = _add_tallies(prev.get(field), rec.get(field))
        folded[key] = merged
    return list(folded.values())
