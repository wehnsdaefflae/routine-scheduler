"""The ONE parser of the durable usage stream (`.control/workflow-usage.jsonl`), and its one
fold from LEGS to RUNS.

Four read-models fold this stream (stats' monthly spend, run_health's recipe buckets,
util_stats' reliability table, compression_stats' roll-up); each used to re-read and re-parse
the whole file per request. This module parses it ONCE per change (stat-fingerprint memo) and
hands every consumer the same parsed records.

A record is one LEG of a run, not one run. A run the operator continues, or one that resumes
after a restart, appends a further record under the same `run_id`, and the fields of a leg
mean two different things: the spend fields (`tokens`, `volume`, `notional_cost`, …) and the
`compression` tally are the leg's OWN,
while `turns`, `utils`, `referrals` and `asks_deferred` are CUMULATIVE — a resumed leg's boot
reseeds them from the prior leg's status (`engine/history.prior_counters`, F131/F132). Summed
record by record, a cumulative field counts every earlier leg again: a conversation answering
ten replies with one util call each read as 55 calls. Everything that counts per run reads
`usage_runs`, the stream folded once per change; `usage_records` is the raw legs.

The returned lists and their records are SHARED — treat them as immutable (fold, filter,
never mutate). A consumer that must annotate copies first. Unparseable lines are skipped,
exactly as every hand parser did.
"""

from __future__ import annotations

from pathlib import Path

from rsched.core import memo
from rsched.core.paths import read_jsonl

from .usage_log import REVISE_LEG, WORKFLOW_USAGE_FILE

#: A leg's own spend — summed across a run's legs (usage_log.spend). Every other field is the
#: newest leg's. `notional_cost` may be null (no completion priced); two nulls stay null.
_LEG_NUMBERS = ("tokens", "cost", "cached_in", "cache_write", "volume", "notional_cost")
#: A leg's own count maps — summed key by key across a run's legs.
_LEG_TALLIES = ("compression",)
#: The CUMULATIVE fields (see the module docstring) — the newest leg's value is the run's.
_CUMULATIVE = ("turns", "utils", "referrals", "asks_deferred")


def stream_path(routines_home: Path) -> Path:
    return routines_home / ".control" / WORKFLOW_USAGE_FILE


def usage_records(routines_home: Path) -> list[dict]:
    """All records — one per LEG — oldest first. Missing file → []."""
    path = stream_path(routines_home)

    return memo.memoized_shared(f"usage-stream:{path}", [path], lambda: read_jsonl(path))


def usage_runs(routines_home: Path) -> list[dict]:
    """One record per RUN — `fold_legs` over `usage_records`, memoized with it. A subrun's
    `<run>#sub<n>` is a run of its own, exactly as its records were.
    """
    path = stream_path(routines_home)
    return memo.memoized_shared(f"usage-runs:{path}", [path],
                                lambda: fold_legs(usage_records(routines_home)))


def _number(value: object) -> float:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else 0


def reading(value: object) -> float | None:
    """One stream number as a READING: a usable float, or None for NO reading at all.

    `_number` answers 0 for an unusable value, which is right when SUMMING a run's legs — a leg
    that recorded nothing adds nothing. It is wrong for an AVERAGE or a MEDIAN, where 0 is itself
    a reading: one malformed row would drag the median and could fire a regression flag by
    itself. So every reader that medians a stream field takes it through here, and a row whose
    `volume` was written as a dict or a stray string is skipped as a reading rather than raising
    out of a read model — the rule `readmodels/stats/stats.py` states for this very stream ("one
    malformed record is skipped whole … never a 500 on the dashboard"). The same definition of a
    number as `_number`'s, so the two never disagree about what one is.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _add_tallies(older: object, newer: object) -> dict:
    out: dict = {}
    for tally in (older, newer):
        for key, value in (tally.items() if isinstance(tally, dict) else ()):
            out[key] = _number(out.get(key)) + _number(value)
    return out


def fold_legs(records: list[dict]) -> list[dict]:
    """One record per RUN, not per leg — the unit every per-run count assumes it has.

    Keep the NEWEST leg (the cumulative fields are right there, and its `status` and `ts` are
    how the run ended) and SUM the per-leg ones — except a narrow revise leg's row, which adds
    its spend and counters and changes nothing else. Measured on this instance 2026-09-23: 50.5% of
    depth-0 records were extra legs (2,445 records over 1,211 runs), so a five-record window
    was often two runs plus their bookkeeping — and one live specimen, a 148-turn leg carrying
    2,080 tokens, dragged a median hard enough to flag a routine that had not changed.

    Order is preserved by first appearance, because every caller slices these by recency. The
    fold never raises: it sits behind a memo every reader shares, so a malformed number counts
    as nothing here and a run with one leg keeps its raw values for the reader to judge.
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
            # A NARROW revise leg did no task (engine/finish/reviseleg.py): it adds its spend and
            # moves the cumulative counters, and the run's status, quality and outcome reading stay
            # the task leg's — read as a fresh verdict, it hid the task leg behind an edit.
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
