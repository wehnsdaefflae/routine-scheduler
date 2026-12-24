"""The SIGNALS a change is judged on — read per run from the durable usage record and compared
between the runs before a change and the runs after it. A routine's input differs from run to
run, so nothing here scores a run's OUTPUT: each signal reads one facet of the PROCESS the same
routine runs for the same Done when — its correctness, completeness or effectiveness.

Every threshold is a plain constant chosen so ONE odd run in a `WINDOW` does not flip a verdict;
the windows are small, so an effect is a pointer for a person to read, never an automatic act.
Unknown is never zero: a signal a run's record does not carry reads None and is left out.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from statistics import fmean, median

from .keys import engine, version_key

#: The most runs read on each side of a change, and the fewest a side needs before a rate verdict
#: says anything — the one window the whole change family reads.
WINDOW = 5
MIN_RUNS = 3


@dataclass(frozen=True)
class Signal:
    """One judged facet of a run: how it is folded over a side, and what difference counts."""

    name: str
    dimension: str      # correctness · completeness · effectiveness
    better: str         # "lower" or "higher"
    how: str            # "mean" of per-run values, or "median" (heavy-tailed: volume, turns, time)
    threshold: float    # mean: the absolute difference that counts; median: the ratio that does
    floor: float = 0.0  # median only: the absolute difference below which a ratio is noise
    label: str = ""


SIGNALS: tuple[Signal, ...] = (
    Signal("failed", "correctness", "lower", "mean", 0.2, label="failed or aborted runs"),
    Signal("challenged", "correctness", "lower", "mean", 0.5, label="claims challenged / run"),
    Signal("disputed", "correctness", "lower", "mean", 0.34, label="claims disputed / run"),
    Signal("holds", "correctness", "lower", "mean", 1.0, label="actions held / run"),
    Signal("util_failures", "correctness", "lower", "mean", 0.1, label="failed util calls"),
    Signal("met_rate", "completeness", "higher", "mean", 0.15, label="owed lines met"),
    Signal("unmet", "completeness", "lower", "mean", 0.5, label="lines left unmet / run"),
    Signal("partial", "completeness", "lower", "mean", 0.2, label="partial finishes"),
    Signal("stages_skipped", "completeness", "lower", "mean", 0.5, label="stages skipped / run"),
    # volume is the whole context a run processed; its floor is the regression heuristic's
    # (regression.VOLUME_FLOOR)
    Signal("volume", "effectiveness", "lower", "median", 1.3, 2_000_000, label="volume / run"),
    Signal("turns", "effectiveness", "lower", "median", 1.3, 5, label="turns / run"),
    Signal("elapsed_s", "effectiveness", "lower", "median", 1.3, 120, label="minutes / run"),
    Signal("interventions", "effectiveness", "lower", "mean", 0.5,
           label="interventions / run"),
    Signal("schema_retries", "effectiveness", "lower", "mean", 1.0, label="schema retries / run"),
    Signal("cache_share", "effectiveness", "higher", "mean", 0.15, label="cache read share"),
)
BY_NAME: dict[str, Signal] = {s.name: s for s in SIGNALS}
DIMENSIONS = ("correctness", "completeness", "effectiveness")
#: The release from which each signal is COUNTED the way it is counted now. A release that
#: changes what a signal counts — the ruler, not the routine — moves its entry, and a run before
#: it reads None for that signal: a changed ruler measures no change.
COUNTED_SINCE = {"challenged": "0.371.1", "disputed": "0.371.1", "holds": "0.371.1",
                 "stages_skipped": "0.366.10"}
#: The signals for runs POOLED across routines (`fleet.py`, `timeline.py`): a cost signal is
#: first divided by its routine's own median (`normalized`), which leaves its absolute floor
#: meaning nothing — the ratio threshold alone decides.
POOLED: tuple[Signal, ...] = tuple(replace(s, floor=0.0) if s.how == "median" else s
                                   for s in SIGNALS)


def _num(value: object) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def _util_failure_share(utils: object) -> float | None:
    calls = ok = 0.0
    for cell in (utils.values() if isinstance(utils, dict) else ()):
        if isinstance(cell, dict):
            calls += sum(_num(v) for v in cell.values())
            ok += _num(cell.get("ok"))
    return (calls - ok) / calls if calls else None


def _count(q: dict, key: str) -> float | None:
    """A quality count, or None when the record does not carry it — a run rebuilt from history
    without its transcript knows its status and spend but not what its verifier challenged, and
    an unknown read as zero would be a measurement nobody made.
    """
    return _num(q[key]) if key in q else None


def run_signals(rec: dict) -> dict[str, float | None]:
    """One run's value per signal; None where the run has no reading (no lines owed, no util
    call, no cache traffic, or a quality count its record does not carry).
    """
    raw = rec.get("quality")
    q: dict = raw if isinstance(raw, dict) else {}
    status = str(rec.get("status") or "")
    owed = (_num(q["owed"]) - _num(q.get("not_due"))) if "owed" in q else 0.0
    read, write = _count(q, "cache_read"), _count(q, "cache_write")
    cache = (read or 0.0) + (write or 0.0)
    elapsed = _count(q, "elapsed_s")
    release = version_key(engine(rec) or "0")
    q = {k: v for k, v in q.items()
         if k not in COUNTED_SINCE or release >= version_key(COUNTED_SINCE[k])}
    return {
        "failed": 1.0 if status in ("failed", "aborted") else 0.0,
        "challenged": _count(q, "challenged"),
        "disputed": _count(q, "disputed"),
        "holds": _count(q, "holds"),
        "util_failures": _util_failure_share(rec.get("utils")),
        "met_rate": _num(q.get("met")) / owed if owed > 0 else None,
        "unmet": _count(q, "unmet"),
        "partial": 1.0 if status == "partial" else 0.0,
        "stages_skipped": _count(q, "stages_skipped"),
        "volume": _num(rec["volume"]) if rec.get("volume") is not None else None,
        "turns": _num(rec.get("turns")),
        "elapsed_s": elapsed,
        "interventions": _count(q, "interventions"),
        "schema_retries": _count(q, "schema_retries"),
        "cache_share": (read or 0.0) / cache if cache else None,
    }


def aggregate(runs: list[dict[str, float | None]], sig: Signal) -> float | None:
    """One signal's reading over the runs given, or None when none of them carries it.

    `fmean`, not `mean`: this is the fleet-wide fold's hottest call, every value is a float, and
    the two agree far below the smallest threshold any Signal compares with.
    """
    values = [v for r in runs if (v := r.get(sig.name)) is not None]
    if not values:
        return None
    return fmean(values) if sig.how == "mean" else median(values)


def compare(before: float | None, after: float | None, sig: Signal) -> int:
    """+1 better, -1 worse, 0 the same or not comparable — after against before."""
    if before is None or after is None:
        return 0
    if sig.how == "mean":
        delta = after - before
        if abs(delta) < sig.threshold:
            return 0
    else:
        if abs(after - before) < sig.floor:
            return 0
        ratio = after / before if before else (sig.threshold if after else 1.0)
        if 1 / sig.threshold < ratio < sig.threshold:
            return 0
        delta = ratio - 1
    return 1 if (delta < 0) == (sig.better == "lower") else -1


def baseline(runs: list[dict]) -> dict[str, float | None]:
    """A routine's own median of each cost signal over the runs given — what `normalized`
    divides by.
    """
    values = [run_signals(r) for r in runs]
    return {s.name: aggregate(values, s) for s in SIGNALS if s.how == "median"}


def normalized(values: dict[str, float | None],
               base: dict[str, float | None]) -> dict[str, float | None]:
    """One run's signals with each cost signal as a ratio to its routine's `baseline` — so the
    runs of routines a hundred times apart in size can be pooled. No baseline, no reading.
    """
    out = dict(values)
    for name, b in base.items():
        v = out.get(name)
        out[name] = v / b if v is not None and b else None
    return out


def judge(before: list[dict], after: list[dict],
          signals: tuple[Signal, ...] = SIGNALS) -> dict:
    """Every signal's two sides and its verdict, then one verdict per dimension: `better`,
    `worse`, `mixed` (both inside it) or `same`. `signals` is `POOLED` for normalized runs.
    """
    out: list[dict] = []
    dims: dict[str, set[int]] = {d: set() for d in DIMENSIONS}
    for sig in signals:
        b, a = aggregate(before, sig), aggregate(after, sig)
        verdict = compare(b, a, sig)
        out.append({"name": sig.name, "label": sig.label, "dimension": sig.dimension,
                    "before": b, "after": a, "verdict": verdict})
        if verdict:
            dims[sig.dimension].add(verdict)
    word = {frozenset(): "same", frozenset({1}): "better", frozenset({-1}): "worse",
            frozenset({1, -1}): "mixed"}
    return {"signals": out, "dimensions": {d: word[frozenset(v)] for d, v in dims.items()}}


def overall(dimensions: dict[str, str]) -> str:
    """One verdict from the three dimensions': `improved` / `regressed` when they moved one way
    only, `mixed` when both, `no effect` when none moved.
    """
    moved = set(dimensions.values()) - {"same"}
    if not moved:
        return "no effect"
    if moved == {"better"}:
        return "improved"
    if moved == {"worse"}:
        return "regressed"
    return "mixed"
