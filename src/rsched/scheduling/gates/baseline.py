"""The gate's BASELINE: the last admitted run that finished ok, which every "since the last
run" check compares against — and the two built-in reasons read off it.

A fire runs before any check is asked when that run did not finish ok (it may have left work
behind), or when the routine's recipe or finish line changed since. `routine.yaml` is NOT on
that surface: a config edit leaves the gate applying as configured, and a manual run skips
admission.

Such a fire asks no check and so records no fingerprint, while the fire after it reads it as the
baseline all the same. The FINGERPRINTS therefore carry forward from the last fire that did ask
(`_carried_prints`); the times do not.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

from rsched.config import RoutineConfig
from rsched.core.paths import read_json
from rsched.runs.registry import TERMINAL_STATES

_RUN_DIR = re.compile(r"\d{8}-\d{6}")

#: The RECIPE files beside the `stages/*.md`. A run reads its recipe at BOOT, so a change
#: counts from when the last ok run STARTED.
CHANGE_SURFACE = ("tuning.yaml", "main.md")

#: The finish line counts from when the last ok run ENDED: a finish reads the line again and
#: then stamps it, and that stamp must not read as the operator changing the goal.
FINISH_LINE = "state/finish-line.json"


def last_ok(routine_dir: Path, current_run_id: str) -> tuple[dict | None, str]:
    """`(last_ok, why_not)` for the newest ADMITTED run — a fire the gate skipped processed
    nothing and is passed over.

    `{run_id, started, ended, fingerprints}` when it finished ok; `(None, reason)` when it did
    not; `(None, "")` when there is no earlier admitted run, which a check needing a baseline
    reads as work. `ended` is when its status was last written, and a status that cannot be
    stat'ed ends at its start, the reading that can only admit more.
    """
    runs = routine_dir / "runs"
    if not runs.is_dir():
        return None, ""
    current_ts = current_run_id.rpartition(":")[2]
    for run_dir in sorted((p for p in runs.iterdir() if p.is_dir()), reverse=True):
        if run_dir.name == current_ts or not _RUN_DIR.fullmatch(run_dir.name):
            continue
        status = read_json(run_dir / "status.json", {})
        if not isinstance(status, dict) or status.get("run_id") == current_run_id:
            continue
        if status.get("outcome") == "skipped":
            continue
        if status.get("state") not in TERMINAL_STATES:
            return None, f"run {run_dir.name} has not finished yet"
        if status.get("outcome") != "ok":
            return None, (f"the last run ({run_dir.name}) ended "
                          f"{status.get('outcome') or status.get('state')}, so it may have "
                          "left work behind")
        gate = read_json(run_dir / "gate.json", {})
        prints = gate.get("fingerprints") if isinstance(gate, dict) else None
        started = datetime.strptime(run_dir.name, "%Y%m%d-%H%M%S").replace(tzinfo=UTC)
        try:
            ended = datetime.fromtimestamp((run_dir / "status.json").stat().st_mtime, UTC)
        except OSError:
            ended = started
        base = {"run_id": status.get("run_id") or run_dir.name,
                "started": started.isoformat(), "ended": ended.isoformat(),
                "fingerprints": prints if isinstance(prints, dict) else {}}
        return (base if base["fingerprints"] else _carried_prints(runs, run_dir.name, base)), ""
    return None, ""


def _carried_prints(runs: Path, newest: str, base: dict) -> dict:
    """`base` with the fingerprints of the last fire that ASKED the checks, when the baseline
    run itself recorded none.

    A fire admitted by a BUILT-IN reason — a pending inbox, a recipe edit, a run that left work
    behind — never asks the declarative checks, so its `gate.json` carries `checks: []` and no
    fingerprint. Read as the baseline it then answers every fingerprint-comparing check with
    "no fingerprint for this check yet", an unknown the gate must count as work: where built-in
    admissions are frequent such a check can never hold a baseline and admits every fire, for
    ever (R4464, measured at 137 of 280 judged fires, 14 unknown answers across three routines).

    Only the FINGERPRINTS carry. `started` and `ended` stay the last ok run's, because they are
    what "new since" is measured from and a widened window would re-read work already done. The
    walk stops at the first earlier run that was not admitted and ok: a run that left work
    behind voids the baseline here exactly as it does above, and its own fingerprints with it.

    WHAT A CARRIED FINGERPRINT CAN MISS, since the carry is only as good as this bound: a thing
    that changed and changed BACK between the fire that recorded the print and this one compares
    equal, and the fire is skipped. Every fire the walk passes over did look, though — an
    admitted run that finished ok ran and read what stood then, and a skipped fire was skipped
    BECAUSE its checks read the state and found nothing. So the only state no fire saw is one
    that appeared and vanished between two fires, which no baseline of any kind reaches: a gate
    compares at fire time and nothing else. The print carried is also never NEWER than the
    baseline run, so where it differs from the newest reading it differs towards admitting.
    """
    for run_dir in sorted((p for p in runs.iterdir() if p.is_dir()), reverse=True):
        if run_dir.name >= newest or not _RUN_DIR.fullmatch(run_dir.name):
            continue
        status = read_json(run_dir / "status.json", {})
        if not isinstance(status, dict):
            return base
        if status.get("outcome") == "skipped":
            continue                    # a skipped fire processed nothing and recorded nothing
        if status.get("state") not in TERMINAL_STATES or status.get("outcome") != "ok":
            return base
        gate = read_json(run_dir / "gate.json", {})
        prints = gate.get("fingerprints") if isinstance(gate, dict) else None
        if isinstance(prints, dict) and prints:
            return {**base, "fingerprints": prints,
                    "fingerprints_from": status.get("run_id") or run_dir.name}
    return base


def changed_since(routine_dir: Path, base: dict) -> str:
    """The first recipe file or finish line modified since the last ok run (`base`) read it,
    or "" — the recipe against that run's start, the finish line against its end.
    """
    try:
        started = datetime.fromisoformat(base["started"]).timestamp()
        ended = datetime.fromisoformat(base["ended"]).timestamp()
    except ValueError:
        return ""
    paths = [(routine_dir / rel, started) for rel in CHANGE_SURFACE]
    paths += [(path, started) for path in sorted((routine_dir / "stages").glob("*.md"))]
    paths.append((routine_dir / FINISH_LINE, ended))
    for path, since in paths:
        try:
            if path.stat().st_mtime > since:
                return str(path.relative_to(routine_dir))
        except OSError:
            continue
    return ""


def baseline_says_run(cfg: RoutineConfig, current_run_id: str) -> tuple[dict | None, str]:
    """`(last_ok, reason)` — a non-empty reason means the fire runs before any check is asked:
    the last admitted run did not finish ok, or the recipe or finish line changed since it did.
    """
    base, why_not = last_ok(cfg.dir, current_run_id)
    if why_not:
        return None, why_not
    if base and (what := changed_since(cfg.dir, base)):
        return base, f"{what} changed since the last ok run"
    return base, ""
