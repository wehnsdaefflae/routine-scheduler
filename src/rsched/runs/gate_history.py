"""The run gate's HISTORY: the verdict that decided each fire, read off `runs/<ts>/gate.json`.

A projection of files already written, never a store of its own. The runner claims the run dir
before it asks admission, so a SKIPPED fire leaves a run dir holding a `gate.json` exactly like
an admitted one's: a skip is a run row with no turns, not a missing row. A `gate.json` without a
`decision` is no verdict, and reads the same as no file.
"""

from __future__ import annotations

from pathlib import Path

from rsched.core import memo
from rsched.core.paths import read_json

#: The gate protocol bounds a reason at a paragraph; a row is clipped to a sentence.
REASON_MAX = 300


def _seconds(raw: object) -> float | None:
    """What a check cost, or None when the record does not say.

    None, never 0.0: a fire recorded before the kit timed its checks has no figure at all, and
    0.0 would claim the check was instant — the one reading that hides a slow check for good.
    A negative figure is no measurement either; the kit's clock is monotonic, so it can only
    come from a hand-written record.
    """
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    return float(raw) if raw >= 0 else None


def _project(raw: object) -> dict | None:
    """One gate.json as a verdict, or None when the file names no decision.

    Per check a reader gets which check it was, what kind of question it asks, whether it found
    work, whether it could be READ at all (`unknown`), what it COST (`elapsed_s`), and the
    sentence it said so in. `unknown` is kept because an unreadable check answers `work` by
    default: dropped, an admission by ignorance reads as an admission by work. `elapsed_s` is
    kept because this projection is the only way a reader reaches a check's own cost, and a
    check nearing the gate's deadline is invisible in every other field it carries. The gate's
    own bookkeeping (`fingerprints`, the next fire's baseline) is projected away.

    This list is a WHITELIST: a key the kit writes and this does not name reaches no reader at
    all, silently. `tests/scheduling/gates/test_gate_history.py` fails when one is dropped.
    """
    if not isinstance(raw, dict) or not raw.get("decision"):
        return None
    checks = raw.get("checks")
    rows = [
        {"id": str(c.get("id") or ""), "kind": str(c.get("kind") or ""),
         "work": bool(c.get("work")), "unknown": bool(c.get("unknown")),
         "elapsed_s": _seconds(c.get("elapsed_s")),
         "reason": str(c.get("reason") or "")[:REASON_MAX]}
        for c in (checks if isinstance(checks, list) else []) if isinstance(c, dict)
    ]
    source = raw.get("source")
    source = source if isinstance(source, dict) else {}
    return {"decision": str(raw["decision"]),
            # why the fire happened at all: schedule | lane | report | trigger | …
            "fire_reason": str(raw.get("fire_reason") or ""),
            "reason": str(raw.get("reason") or "")[:REASON_MAX],
            "checks": rows,
            # whose checks were asked — `run` (the gate the last run wrote) or `routine`, ""
            # when none was asked — and why a run's own gate was set aside, when one was
            "source": str(source.get("kind") or ""),
            "rejected": str(source.get("rejected") or "")[:REASON_MAX]}


def verdict(run_dir: Path) -> dict | None:
    """The gate's verdict on the fire that made `run_dir` — None when no gate judged it.

    Memoized on gate.json's own stat; the caller gets a copy, so it cannot reach into the cache.
    """
    path = Path(run_dir) / "gate.json"
    return memo.memoized(f"gate-verdict:{path}", [path], lambda: _project(read_json(path, {})))
