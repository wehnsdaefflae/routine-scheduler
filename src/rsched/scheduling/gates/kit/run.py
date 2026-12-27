"""The gate's jail entry: answer every declarative check, then decide. Standard library only.

Run as `python -I run.py '<context json>'` inside the jail `gates/prepare.py` builds. `-I`
keeps this directory off the import path, so the entry puts it there itself. argv[1] is
`{version: 2, routine, routine_dir, routines_home, libraries_home, now, last_ok: {run_id,
started, ended, fingerprints} | null, checks, admit_reason?, source?}`; stdout is `{version: 1,
decision, reason, checks: [{id, kind, work, reason, elapsed_s, fingerprint?}], source?}`,
`source` echoed untouched. `elapsed_s` is what that one check cost of the gate's deadline:
nothing else times a gate, so without it a check at 44 s of a 45 s deadline and one at 0.3 s
read alike until the fire is lost. An `admit_reason` already decided "run": the checks then
only say WHICH have work.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import kit_local
import kit_net
from kit_common import Answer, UnknownError

MAX_REASON = 1000

#: The function answering each kind of the vocabulary but `script`, which is the routine's own
#: predicate and runs in a jail of its own.
CHECKS = {
    "mail": kit_net.mail,
    "url_changed": kit_net.url_changed,
    "files_changed": kit_local.files_changed,
    "unpaired_files": kit_local.unpaired_files,
    "repo_changed": kit_local.repo_changed,
    "runs_since": kit_local.runs_since,
    "state": kit_local.state,
    "dates": kit_local.dates,
    "weekdays": kit_local.weekdays,
    "max_quiet": kit_local.max_quiet,
}


def _unreadable(check: dict, row: dict, what: str) -> Answer:
    """What a check that could not be READ answers: its `on_unknown` policy, WORK by default.

    The reason names what could not be checked either way, and `unknown` marks the row, so a
    gate.json reader can always tell an admission by ignorance from an admission by work.
    """
    row["unknown"] = True
    if str(check.get("on_unknown") or "run") == "skip":
        row["on_unknown"] = "skip"
        return False, f"could not check ({what}) — on_unknown: skip, so no work", ""
    return True, f"could not check — {what}", ""


def evaluate(ctx: dict) -> dict:
    """Answer every declarative check and decide. Never raises: a check that errors is work,
    unless the check itself declares `on_unknown: skip`.
    """
    results = []
    for i, check in enumerate(ctx.get("checks") or []):
        kind = check.get("kind")
        if kind == "script":
            continue                       # the custom predicate runs in its own jail
        cid = str(check.get("id") or f"c{i + 1}")
        row: dict = {"id": cid, "kind": kind}
        started = time.perf_counter()
        try:
            work, reason, fingerprint = CHECKS[kind]({**check, "id": cid}, ctx)
        except UnknownError as exc:
            work, reason, fingerprint = _unreadable(check, row, str(exc))
        except Exception as exc:
            work, reason, fingerprint = _unreadable(
                check, row, f"{type(exc).__name__}: {exc}")
        # Timed whatever it answered: a check that spends the deadline failing is exactly the
        # one worth seeing, and the clock is monotonic so a wall-clock step cannot make it
        # negative.
        row.update(work=bool(work), reason=reason[:300],
                   elapsed_s=round(time.perf_counter() - started, 3))
        if fingerprint:
            row["fingerprint"] = fingerprint
        results.append(row)
    working = [r for r in results if r["work"]]
    if admit := str(ctx.get("admit_reason") or ""):
        # A reason found before any check (inbox freight, a job's own clock, …) already
        # decided "run"; the checks were asked anyway, so a routine that keeps jobs learns
        # which of them have work from the rows in gate.json.
        found = "; ".join(f"{r['kind']}: {r['reason']}" for r in working)
        return {"version": 1, "decision": "run",
                "reason": _cap(admit + (f"; {found}" if found else "")), "checks": results}
    if working:
        reason = "; ".join(f"{r['kind']}: {r['reason']}" for r in working)
        decision = "run"
    elif results:
        reason = "Nothing to do — " + "; ".join(f"{r['kind']}: {r['reason']}" for r in results)
        decision = "skip"
    else:
        reason, decision = "no declarative checks", "skip"
    return {"version": 1, "decision": decision, "reason": _cap(reason), "checks": results}


def _cap(text: str) -> str:
    text = text.strip() or "no reason given"
    return text if len(text) <= MAX_REASON else text[:MAX_REASON - 1] + "…"


def main(argv: list[str]) -> int:
    """Answer the context in `argv[1]` on stdout as one protocol object; always exit 0, since a
    gate that cannot read its own configuration says run rather than failing silent.
    """
    try:
        ctx = json.loads(argv[1])
        out = evaluate(ctx)
        if isinstance(ctx.get("source"), dict):
            out["source"] = ctx["source"]
    except Exception as exc:
        out = {"version": 1, "decision": "run", "checks": [],
               "reason": _cap(f"the gate could not read its own configuration ({exc}) — "
                              "running rather than guessing")}
    sys.stdout.write(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
