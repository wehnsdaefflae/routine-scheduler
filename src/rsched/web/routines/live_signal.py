"""Reaching a run that is already going: its web-owned `control.json`, read by the engine at the
next turn boundary.

The web never writes anything else under a live run. A config edit is announced here rather than
applied silently: the engine adopts the fields that can change mid-run and tells the run every
one that changed.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import HTTPException

from rsched.core.ids import now_iso, parse_run_id
from rsched.core.paths import atomic_write_json, file_lock, read_json
from rsched.runs import registry


def merge_control(run_dir: Path, updates: dict) -> None:
    """Merge `updates` into the run's control.json, under its lock. The one writer path for every
    mid-run signal, so no endpoint can drop a sibling's pending one.
    """
    with file_lock(run_dir / ".control.lock") as acquired:
        if not acquired:
            raise HTTPException(409, "run controls are busy — retry this change")
        ctrl = read_json(run_dir / "control.json")
        ctrl = dict(ctrl) if isinstance(ctrl, dict) else {}
        ctrl.update(updates)
        atomic_write_json(run_dir / "control.json", ctrl)


def active_run_dir(info: registry.RoutineInfo) -> Path | None:
    """The live run's directory, or None when nothing is running."""
    if not info.active_run:
        return None
    try:
        _, ts = parse_run_id(info.active_run.run_id)
    except ValueError:
        return None
    d = info.cfg.dir / "runs" / ts
    return d if d.is_dir() else None


def signal_config_change(info: registry.RoutineInfo, fields: list[str], values: dict) -> bool:
    """Tell a live run that these config fields changed; False when nothing is running.

    `values` is what the live-adoptable ones now hold (`configflow.CLASSIFICATION`); keys outside
    `fields` are not sent.
    """
    run_dir = active_run_dir(info)
    if run_dir is None or not fields:
        return False
    merge_control(run_dir, {"config_change": {"fields": list(fields),
                                              "values": {k: v for k, v in values.items()
                                                         if k in fields},
                                              "ts": now_iso()}})
    return True
