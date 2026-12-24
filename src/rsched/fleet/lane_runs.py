"""Lane runs — the in-flight state of a sequential lane fire, one file per lane.

Firing a lane's members back to back takes progress state that outlives a daemon tick, and a
restart: `<routines_home>/.control/lane-runs/<lane_id>.json` exists exactly while that lane's
chain is in flight. A record SNAPSHOTS the members and the resolved failure policy when it is
armed, so editing or deleting the lane never changes a chain already running, and the file path
is the lane id, so a lane has at most one chain. This module owns the record's shape and file
IO; the daemon advances it, and the callers that arm validate the members.
"""

from __future__ import annotations

import uuid
from pathlib import Path

from rsched.core.ids import now_iso
from rsched.core.paths import atomic_write_json, file_lock, read_json

from .lanes import DEFAULT_ON_FAILURE, LANE_RUNS_DIR, ON_FAILURE, arm_lock_path


def new_id() -> str:
    """A handle for logs and the UI; the FILE is keyed by the lane id, never by this."""
    return f"lr-{uuid.uuid4().hex[:8]}"


def runs_dir(routines_home: Path) -> Path:
    return Path(routines_home) / LANE_RUNS_DIR


def run_file(routines_home: Path, lane_id: str) -> Path:
    return runs_dir(routines_home) / f"{lane_id}.json"


def read(routines_home: Path, lane_id: str) -> dict | None:
    """The in-flight run for a lane, or None. A corrupt file reads as None."""
    rec = read_json(run_file(routines_home, lane_id))
    return rec if isinstance(rec, dict) else None


def save(routines_home: Path, rec: dict) -> None:
    atomic_write_json(run_file(routines_home, str(rec["lane_id"])), rec)


def remove(routines_home: Path, lane_id: str) -> bool:
    """Delete the in-flight file (chain done, stopped or cancelled); True if there was one."""
    path = run_file(routines_home, lane_id)
    existed = path.exists()
    path.unlink(missing_ok=True)
    return existed


def in_flight(routines_home: Path) -> list[dict]:
    """Every in-flight lane run on disk. Corrupt files are skipped."""
    d = runs_dir(routines_home)
    if not d.is_dir():
        return []
    out: list[dict] = []
    for path in sorted(d.glob("*.json")):
        rec = read_json(path)
        if isinstance(rec, dict) and rec.get("lane_id"):
            out.append(rec)
    return out


def arm(routines_home: Path, lane: dict, *, default_on_failure: str,
        armed_by: str = "ui") -> dict | None:
    """Arm a sequential fire of `lane` (a `lanes` record) and return the new in-flight
    record, or None when the lane is ALREADY in flight — a lane fires as one chain at a time,
    and the caller decides how to say so.

    The check and the write are one critical section under the lane's flock: the writers are
    the daemon loop, web-layer threads and engine processes, and without it a lane could be
    armed twice and fire two chains at once.
    """
    lane_id = str(lane.get("id") or "")
    if not lane_id:
        raise ValueError("lane has no id")
    runs_dir(routines_home).mkdir(parents=True, exist_ok=True)
    with file_lock(arm_lock_path(routines_home, lane_id)):
        if run_file(routines_home, lane_id).exists():
            return None
        rec = _new_record(lane, lane_id, default_on_failure, armed_by)
        save(routines_home, rec)
        return rec


def _new_record(lane: dict, lane_id: str, default_on_failure: str, armed_by: str) -> dict:
    """A chain at its start. The failure policy is resolved NOW — the lane's own override,
    else the instance default — and the members are copied, so later edits never reach it.
    """
    override = lane.get("on_failure")
    resolved = override if override in ON_FAILURE else (
        default_on_failure if default_on_failure in ON_FAILURE else DEFAULT_ON_FAILURE)
    return {
        "id": new_id(),
        "lane_id": lane_id,
        "name": str(lane.get("name") or ""),
        "members": [dict(m) for m in lane.get("members") or []],    # fired once each, in order
        "on_failure": resolved,
        "cursor": 0,                # index into members of the next one to fire
        "current_run": None,        # run_id of the member in flight
        "status": "pending",        # pending | running | done | stopped
        "log": [],                  # per-member {slug, run_id, state, outcome} as they finish
        "armed_by": armed_by,
        "created": now_iso(),
        "ended": None,
    }
