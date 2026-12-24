"""Did the change do what its proposer PROMISED? — the `expect` contract a change declares
(`rsched/changecontracts.py`), scored against the runs: the TARGETED reading, beside the general
verdict rather than instead of it.

Each target is read once per run — a friction signature, a health event or a judged signal — on
the runs BEFORE the contract's stamp and on the runs of the CHANGED KEY after it, and scores
`confirmed`, `no_effect`, `regressed` (the one verdict that argues for the `rollback`) or
`underexposed`, which is unjudged and never a soft no. A contract's verdict is its worst target's.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from rsched.changecontracts import contract_path, problem
from rsched.core import memo
from rsched.core.paths import read_jsonl
from rsched.core.stamps import at_or_after, instant
from rsched.health import stream as health_stream
from rsched.runs.usage_stream import stream_path

from . import effects, moment
from .keys import segments
from .signals import BY_NAME, WINDOW, aggregate, compare, run_signals

#: The share of a side's runs a friction or health target must move by to count. Half: with the
#: two runs a side these claims are written for, one run's worth of difference is the smallest
#: reading that is not a single run's slip. A target whose vocabulary entry is younger than the
#: runs before the contract reads 0.0 there, not unknown — only a contract written AFTER its
#: signature existed is evidence.
SHARE_MOVE = 0.5
#: Worst first — a contract's verdict is the first of these any of its targets scored.
PRECEDENCE = ("regressed", "underexposed", "no_effect", "confirmed")

Reading = float | None


def _when(ts: object) -> datetime:
    """`ts` as an instant, or the epoch — a total order for the newest-first sort. A row whose
    stamp names no moment sorts oldest rather than crashing the whole reading: the file is
    hand-trimmed, and one unreadable stamp must not cost the contracts around it.
    """
    return instant(ts) or datetime.fromtimestamp(0, tz=UTC)


def _reading(rec: dict, kind: str, name: str, health: set[tuple[str, str]]) -> Reading:
    """One run's reading of one target, or None when the run has no reading for it."""
    if kind == "friction":
        found = moment.frictions_of(rec)
        return None if found is None else float(name in found)
    if kind == "health":
        run_id = str(rec.get("run_id") or "")
        return float((run_id, name) in health) if run_id else None
    return run_signals(rec).get(name)


def _side(runs: list[dict], kind: str, name: str,
          health: set[tuple[str, str]]) -> tuple[float | None, int]:
    """A side's reading of one target and how many runs it was read from — None when none of
    them carried a reading.

    A judged signal is folded by `signals.aggregate` (the median of the heavy-tailed ones, the
    mean of the rest). A friction or health target is a share of the side's runs, so its fold is
    the mean by construction.
    """
    values = [v for rec in runs if (v := _reading(rec, kind, name, health)) is not None]
    if not values:
        return None, 0
    if kind == "signal" and (sig := BY_NAME.get(name)) is not None:
        return aggregate([{name: v} for v in values], sig), len(values)
    return sum(values) / len(values), len(values)


def _moved(kind: str, name: str, before: float, after: float) -> str:
    """Which way the reading moved — `""` when the difference is below its threshold.

    A judged signal is asked through `signals.compare`, so a contract and the general verdict
    can never disagree about whether a number moved at all; its answer is in terms of the
    signal's own direction of good and is translated back to the contract's raw `down`/`up`.
    """
    if kind == "signal" and (sig := BY_NAME.get(name)) is not None:
        verdict = compare(before, after, sig)
        if verdict == 0:
            return ""
        return "down" if (verdict == 1) == (sig.better == "lower") else "up"
    if abs(after - before) < SHARE_MOVE:
        return ""
    return "down" if after < before else "up"


def _score_target(target: str, contract: dict, before: list[dict], after: list[dict],
                  health: set[tuple[str, str]]) -> dict:
    """One target's two readings and its verdict: `underexposed` while the changed key has fewer
    than the contract's `runs` or either side has no reading.
    """
    kind, _, name = str(target).partition(":")
    was, n_before = _side(before, kind, name, health)
    now, n_after = _side(after, kind, name, health)
    row = {"target": target, "before": was, "after": now,
           "runs_before": n_before, "runs_after": n_after}
    if len(after) < int(contract["runs"]) or was is None or now is None:
        return {**row, "verdict": "underexposed", "moved": ""}
    moved = _moved(kind, name, was, now)
    verdict = ("no_effect" if not moved else
               "confirmed" if moved == contract["direction"] else "regressed")
    return {**row, "verdict": verdict, "moved": moved}


def _windows(runs: list[dict], ts: object) -> tuple[list[dict], list[dict]]:
    """The runs before the contract's stamp (at most `WINDOW`) and the runs of the CHANGED KEY
    after it — the segment the first run after the contract falls in, capped at `WINDOW`.

    A contract whose routine has no run after it yet gets an empty after-side rather than the
    newest segment: a claim is read on the runs that followed it, never on the ones that did not.
    """
    before = [r for r in runs if not at_or_after(r.get("ts"), ts)]
    after = [r for r in runs if at_or_after(r.get("ts"), ts)]
    if not after:
        return before[-WINDOW:], []
    first = after[0].get("run_id")
    segment = next((seg.runs for seg in segments(runs)
                    if any(r.get("run_id") == first for r in seg.runs)), after)
    changed = [r for r in segment if at_or_after(r.get("ts"), ts)]
    return before[-WINDOW:], changed[:WINDOW]


def _general(verdicts: list[dict], after: list[dict]) -> str:
    """The GENERAL verdict beside this contract's: the change whose window the contract's
    after-side opens on, by the run that opened it. `""` when no change covers it — a first
    segment has no boundary before it, and a verdict invented for one would be a reading of
    nothing.
    """
    if not after:
        return ""
    opened = after[0].get("run_id")
    return next((str(ch.get("verdict") or "") for ch in verdicts
                 if ch.get("run_id") == opened), "")


def score(routines_home: Path, slug: str) -> dict:
    """Every contract this routine declared, newest first, each with its targeted verdict.

    `{routine, contracts: [...], malformed}` — a contract row carries the claim as written, its
    per-target readings, its own verdict and the `general` verdict of the change it sits on, so a
    reader sees the two readings together and never has to take the targeted one on its own.
    Memoized on the contract file, the usage stream and the health stream — every input that
    can move it.

    A row that is not a contract (`changecontracts.problem`) is SKIPPED, so one malformed row in
    a hand-trimmed file does not cost the rest, and COUNTED in `malformed`: a proposer whose
    writes never score is a defect to see rather than a quiet zero.
    """
    runs_home = Path(routines_home)
    path = contract_path(runs_home / slug)

    def compute() -> dict:
        rows = read_jsonl(path)
        contracts = [row for row in rows if not problem(row)]
        runs = effects.routine_runs(runs_home).get(slug, [])
        verdicts = effects.changes(runs_home)["routines"].get(slug, [])
        health = {(str(rec.get("run_id") or ""), str(rec.get("event") or ""))
                  for rec in health_stream.health_records(runs_home)
                  if str(rec.get("routine") or "") == slug}
        out = []
        for contract in contracts:
            before, after = _windows(runs, contract.get("ts"))
            scored = [_score_target(t, contract, before, after, health)
                      for t in contract["targets"]]
            found = {row["verdict"] for row in scored}
            out.append({**contract,
                        "verdict": next(v for v in PRECEDENCE if v in found),
                        "targets_scored": scored,
                        "runs_on_key": len(after),
                        "general": _general(verdicts, after)})
        out.sort(key=lambda row: _when(row.get("ts")), reverse=True)
        return {"routine": slug, "contracts": out,
                "malformed": len(rows) - len(contracts)}

    sources = [path, stream_path(runs_home), health_stream.stream_path(runs_home)]
    return memo.memoized_shared(f"change-contracts:{slug}:{path}", sources, compute)
