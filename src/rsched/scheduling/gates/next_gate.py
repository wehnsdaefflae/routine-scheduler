"""The NEXT FIRE'S GATE: the checks a run writes for the fire after it, and which checks a
fire therefore asks (docs/run-gates.md "Checks a run writes for the next fire").

The run that just did the work knows what would make the next fire worth having, so it may
write `state/next-gate.json` — `{"why": ..., "checks": [...]}` in the `checks` vocabulary — and
those REPLACE the routine's for the next scheduled fire. A run cannot remove a built-in reason,
name `script`, or lengthen the routine's own `max_quiet`; a file with anything wrong in it
falls back to the routine's gate, and the fire's `gate.json` records why.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from . import checks as vocabulary

if TYPE_CHECKING:
    from rsched.config import RoutineConfig

#: Where a run writes the next fire's checks, relative to the routine's directory.
FILE = "state/next-gate.json"
#: A gate is a short list of specific questions; one that needs more is a recipe's job.
MAX_CHECKS = 12
WHY_MAX = 300


def floor_days(checks: list[dict]) -> int | None:
    """The routine's own backstop — the fewest `max_quiet` days its gate allows, or None."""
    days = [c["days"] for c in checks if c.get("kind") == "max_quiet"
            and isinstance(c.get("days"), int) and not isinstance(c.get("days"), bool)]
    return min(days) if days else None


def read(routine_dir: Path) -> tuple[dict | None, str]:
    """`(doc, problem)` — `(None, "")` when no run-written gate stands: no file, or an empty
    `checks` list, which is how a run hands the next fire back to the routine's gate.
    """
    path = Path(routine_dir) / FILE
    if not path.is_file():
        return None, ""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        return None, f"{FILE} does not parse: {exc}"
    if not isinstance(raw, dict) or not isinstance(raw.get("checks"), list):
        return None, f"{FILE} must be an object with a `checks` list"
    if not raw["checks"]:
        return None, ""
    return raw, ""


def judge(routine_checks: list[dict], doc: dict,
          routine_dir: Path | None = None) -> tuple[list[dict], str]:
    """`(the checks the next fire asks, "")`, or `([], why the routine's gate applies)`.

    The routine's `max_quiet` is the FLOOR: always asked, shortened by a run but never
    lengthened, and a routine whose gate carries none takes no run-written gate at all.

    With `routine_dir` the folder parameters are read against the filesystem as well, which
    is the only judgement here that is not structural. A run that points a folder check at a
    FILE has written a gate no fire can answer: unknown counts as work, so it would admit
    every fire of that routine for as long as the file stood, and nothing would say so. The
    routine's own gate applies instead and the fire's `gate.json` records why.
    """
    floor = floor_days(routine_checks)
    if floor is None:
        return [], ("the routine's own gate carries no max_quiet backstop, and a run-written "
                    "gate needs one (only the operator sets it)")
    checks = doc["checks"]
    if len(checks) > MAX_CHECKS:
        return [], f"{len(checks)} checks — a run-written gate holds at most {MAX_CHECKS}"
    if not all(isinstance(c, dict) for c in checks):
        return [], "every entry of `checks` must be an object"
    if any(c.get("kind") == "script" for c in checks):
        return [], "`script` is the routine's own predicate (scripts/admit.py), not a run's"
    days = floor
    for c in checks:
        d = c.get("days")
        if c.get("kind") != "max_quiet" or not isinstance(d, int) or isinstance(d, bool):
            continue
        if d > floor:
            return [], (f"max_quiet {d} days is longer than the routine's own {floor} — a run "
                        "may shorten the backstop, never lengthen it")
        days = min(days, d)
    effective = [*(c for c in checks if c.get("kind") != "max_quiet"),
                 {"kind": "max_quiet", "id": "backstop", "days": days}]
    if problems := vocabulary.validate(effective):
        return [], "; ".join(p.replace("run_gate.checks", "checks") for p in problems)[:600]
    if routine_dir is not None \
            and (problems := vocabulary.folder_problems(effective, Path(routine_dir))):
        return [], "; ".join(problems)[:600]
    return effective, ""


def compose(cfg: RoutineConfig) -> tuple[list[dict], dict]:
    """`(checks, source)` for this fire: the last run's own gate when it stands, else the
    routine's. `source` is what the fire's `gate.json` records — `{"kind": "routine"}`,
    plus `rejected` when a run-written gate was there and could not be used, or
    `{"kind": "run", "why", "written", "checks"}`.
    """
    routine = list(cfg.run_gate.checks)
    if not cfg.run_gate.run_written:
        return routine, {"kind": "routine"}
    doc, problem = read(cfg.dir)
    if doc is not None:
        checks, problem = judge(routine, doc, Path(cfg.dir))
        if not problem:
            return checks, {"kind": "run", "why": str(doc.get("why") or "")[:WHY_MAX],
                            "written": _mtime(Path(cfg.dir) / FILE), "checks": checks}
    return routine, ({"kind": "routine", "rejected": problem} if problem
                     else {"kind": "routine"})


def checks_in_force(routine_checks: list[dict], gate: dict | None) -> list[dict]:
    """The checks a fire actually asked, read back from its `gate.json` — what a job ledger
    maps check ids to jobs with. A run-written gate records its own list; anything else asked
    the routine's.
    """
    source = gate.get("source") if isinstance(gate, dict) else None
    if isinstance(source, dict) and source.get("kind") == "run" \
            and isinstance(source.get("checks"), list):
        return [c for c in source["checks"] if isinstance(c, dict)]
    return list(routine_checks)


def _mtime(path: Path) -> str:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(timespec="seconds")
    except OSError:
        return ""
