"""The gate's BASELINE: the last admitted run that finished ok, which every "since the last
run" check compares against — and the two built-in reasons read off it.

A fire runs before any check is asked when that run did not finish ok (it may have left work
behind), or when the routine's recipe or finish line changed since. `routine.yaml` is NOT on
that surface: a config edit leaves the gate applying as configured, and a manual run skips
admission.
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
        return {"run_id": status.get("run_id") or run_dir.name,
                "started": started.isoformat(), "ended": ended.isoformat(),
                "fingerprints": prints if isinstance(prints, dict) else {}}, ""
    return None, ""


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
