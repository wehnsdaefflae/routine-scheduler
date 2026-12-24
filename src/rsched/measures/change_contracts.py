"""Did the change do what its proposer PROMISED? — the `expect` contract, scored.

`change_effects` judges every change on the general signals, and `change_frictions` asks whether
the failures that repeated before it came back. Neither reads what the change was FOR. A
proposer that changes one thing writes a contract beside it first
(`rsched/changecontracts.py`): the signature it expects to move, which way, and how many
runs on the changed key it wants before anyone judges the claim. This module reads that claim back
against the runs — the TARGETED reading, beside the general verdict rather than instead of it.

Per target, one reading per run, from the vocabulary the target names:

- `friction:<signature>` — did the run carry it (measures/frictions.py)? A run with no recorded
  frictions reads UNKNOWN and is counted on neither side, the rule `change_frictions` already
  holds: unknown is never clean.
- `health:<event>` — did the health stream file that event for the run?
- `signal:<name>` — the run's value for that judged signal (`change_signals.run_signals`), None
  where the run has no reading.

The two sides are the runs BEFORE the contract's own stamp (at most `WINDOW`) and the runs on the
CHANGED KEY after it — the behaviour-key segment (`change_keys.segments`) the first run after the
contract falls in, which is what "N runs on the changed key" means: a routine re-edited before
the claim had its runs has destroyed its own evidence, and the segment ending is exactly that.

The verdicts:

- `confirmed` — every target moved the way the contract said;
- `no_effect` — a target did not move past its threshold;
- `regressed` — a target moved the OTHER way, which is the only verdict that argues for the
  `rollback` commit the contract named;
- `underexposed` — the changed key has fewer than `runs` runs yet, or a target has no reading
  on one of its sides. It is NOT a soft no: a claim nobody can read yet is unjudged, and the
  rejected-edit record a proposer learns from must never be fed by one.

A contract's verdict folds its targets worst-first: `regressed`, then `underexposed`, then
`no_effect`, then `confirmed`. A claim is confirmed only when every signature it named moved;
one that cannot be read yet leaves the claim untested rather than unmet.

What moving MEANS is not re-invented here. A judged signal uses `change_signals.compare`, whose
thresholds and medians are the calibrated ones the general verdict runs on, translated back from
"better/worse" to the contract's raw `up`/`down`. A friction or health target reads as a SHARE of
the runs on its side, where `SHARE_MOVE` is half of them — with two runs a side, the smallest
honest claim is one run's worth of difference.

A KNOWN BOUND, and it belongs here rather than in a caller's head: a target whose vocabulary
entry is younger than the runs before the contract reads 0.0 on that side instead of unknown
(the health stream has no row for an event that did not exist, and `change_signals.COUNTED_SINCE`
governs only the signals it names). A contract written about a brand-new event will therefore
read `confirmed` against a before-side of zeros, and only a contract written AFTER the signature
existed is evidence. Nothing here reverts, proposes or refuses anything — flag-first, like the
rest of this family.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from rsched.changecontracts import contract_path, problem
from rsched.core import memo
from rsched.core.paths import read_jsonl
from rsched.core.stamps import at_or_after, instant
from rsched.health.health_stream import health_records
from rsched.runs.usage_stream import stream_path

from . import change_effects, change_frictions
from .change_fleet import WINDOW
from .change_keys import segments
from .change_signals import SIGNALS, Signal, aggregate, compare, run_signals

#: The share of a side's runs a friction or health target must move by to count. Half: with the
#: two runs a side these claims are written for, one run's worth of difference is the smallest
#: reading that is not a single run's slip.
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


def _signal(name: str) -> Signal | None:
    return next((s for s in SIGNALS if s.name == name), None)


def _reading(rec: dict, kind: str, name: str, health: set[tuple[str, str]]) -> Reading:
    """One run's reading of one target, or None when the run has no reading for it."""
    if kind == "friction":
        found = change_frictions.frictions_of(rec)
        return None if found is None else float(name in found)
    if kind == "health":
        run_id = str(rec.get("run_id") or "")
        return float((run_id, name) in health) if run_id else None
    return run_signals(rec).get(name)


def _side(runs: list[dict], kind: str, name: str,
          health: set[tuple[str, str]]) -> tuple[float | None, int]:
    """A side's reading of one target and how many runs it was read from — None when none of
    them carried a reading.

    A judged signal is folded by `change_signals.aggregate`, which takes the MEDIAN of the
    heavy-tailed ones (volume, turns, wall time: one outsized run must not decide) and the mean
    of the rest. A friction or health target is a share of the side's runs, so its fold is the
    mean by construction.
    """
    values = [v for rec in runs if (v := _reading(rec, kind, name, health)) is not None]
    if not values:
        return None, 0
    if kind == "signal" and (sig := _signal(name)) is not None:
        return aggregate([{name: v} for v in values], sig), len(values)
    return sum(values) / len(values), len(values)


def _moved(kind: str, name: str, before: float, after: float) -> str:
    """Which way the reading moved — `""` when the difference is below its threshold.

    A judged signal is asked through `change_signals.compare`, so a contract and the general
    verdict can never disagree about whether a number moved at all; its answer is in terms of
    the signal's own direction of good and is translated back to the contract's raw `down`/`up`.
    """
    if kind == "signal" and (sig := _signal(name)) is not None:
        verdict = compare(before, after, sig)
        if verdict == 0:
            return ""
        return "down" if (verdict == 1) == (sig.better == "lower") else "up"
    if abs(after - before) < SHARE_MOVE:
        return ""
    return "down" if after < before else "up"


def _score_target(target: str, contract: dict, before: list[dict], after: list[dict],
                  health: set[tuple[str, str]]) -> dict:
    """One target's reading and verdict (module docstring)."""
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
    segment = next((members for _key, members in segments(runs)
                    if any(r.get("run_id") == first for r in members)), after)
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
    Memoized on the contract file and the usage stream, the two inputs that can move it.

    A row that is not a contract (`changecontracts.problem`) is SKIPPED — the file is written by
    proposers and hand-trimmed like every other JSONL stream here, so one malformed row must not
    cost the rest. It is not silent either: `malformed` counts them, because a proposer whose
    writes never score is a defect to see rather than a quiet zero.
    """
    runs_home = Path(routines_home)
    path = contract_path(runs_home / slug)

    def compute() -> dict:
        rows = read_jsonl(path)
        contracts = [row for row in rows if not problem(row)]
        runs = change_effects.routine_runs(runs_home).get(slug, [])
        verdicts = change_effects.changes(runs_home)["routines"].get(slug, [])
        health = {(str(rec.get("run_id") or ""), str(rec.get("event") or ""))
                  for rec in health_records(runs_home)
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

    return memo.memoized_shared(f"change-contracts:{slug}:{path}",
                                [path, stream_path(runs_home)], compute)
