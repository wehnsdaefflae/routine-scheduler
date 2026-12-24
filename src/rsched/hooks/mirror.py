"""The hook rows of the mechanisms whose own store is still the truth: a consequence reminder
written or disposed of, a run-tree message, a mid-run injection.

Each function builds the mechanism's one configuration of a hook and appends it best-effort:
it returns the id it wrote or "", and never raises into the write or delivery it records. A
report or an item has no function here — its hook is its source, built by its own package.
"""

from __future__ import annotations

from pathlib import Path

from rsched.core.ids import now_iso

from . import store
from .model import DEFAULT_DISPOSITION, DEFAULT_TRIGGER_KIND, HOLDING_KINDS, Hook, addressee


def record_reminder(routines_home: Path, *, record: dict, routine: str, run_id: str,
                    target: str = "", disposition: str = "") -> str:
    """Mirror a consequence reminder as a hook: `trigger: match`.

    `record` is the reminder's own record, taken whole so the WHOLE definition reaches the
    stream (`reach` and `created_run` included) and a reader can rebuild the store from the
    row. The tallies are left out: they are per-routine evidence with their own writer, and a
    mirrored counter would have two. The delivery is derived, never stored twice: a holding
    kind holds the action, every other rides the turn boundary.

    An empty `target` means the routine set it on ITSELF — addressed `self`, since its own
    slug would make a self-hook indistinguishable from one a sibling set on it. `disposition`
    overrides the record's own, for a later row that disposes of the hook.
    """
    kind = str(record.get("kind") or DEFAULT_TRIGGER_KIND)
    who = addressee("routine", target) if target else addressee("self")
    payload = {"description": str(record.get("description") or ""),
               "scope": str(record.get("scope") or "")}
    for field_name in ("reach", "created_run"):
        if value := str(record.get(field_name) or ""):
            payload[field_name] = value
    return store.append(routines_home, Hook(
        id=str(record.get("id") or ""), source="reminder",
        trigger={"kind": "match", "match": kind, "regex": str(record.get("regex") or "")},
        addressee=who, payload=payload,
        delivery="hold_before_action" if kind in HOLDING_KINDS else "turn_boundary",
        disposition=str(disposition or record.get("disposition") or DEFAULT_DISPOSITION),
        origin={"routine": routine, "run_id": run_id}, ts=now_iso()))


def record_runtree(routines_home: Path, *, hook_id: str, routine: str, run_id: str,
                   turn: int, addressee: str, title: str, delivered: bool) -> str:
    """Mirror a RUN-TREE message as a hook: `trigger: send`, addressee `parent` or
    `child:<label>`, delivery `turn_boundary`.

    `disposition` is `settled` when the freight was filed and `open` when that write failed —
    the one thing a reader cannot reconstruct from the two runs' transcripts, since a run-tree
    message gets no report row to carry it.
    """
    return store.append(routines_home, Hook(
        id=str(hook_id), source="runtree",
        trigger={"kind": "send"}, addressee=str(addressee),
        payload={"title": title}, delivery="turn_boundary",
        disposition="settled" if delivered else "open",
        origin={"routine": routine, "run_id": run_id, "turn": turn}, ts=now_iso()))


def record_injection(routines_home: Path, *, run_id: str, turn: int, via: str,
                     text: str, routine: str = "") -> str:
    """Mirror a mid-run injection as a hook: `trigger: send`, addressee `run:<run_id>`,
    delivery `turn_boundary`, disposition `settled` — it is consumed once.

    The id is `inj-<run_id>-t<turn>`: an injection has no id of its own, and the run and turn
    it was DELIVERED at identify it, so a replayed leg re-delivering the same message cannot
    double-count it. `via` is kept because it says who spoke, which the text does not.
    """
    return store.append(routines_home, Hook(
        id=f"inj-{run_id}-t{turn}", source="injection",
        trigger={"kind": "send", "via": via},
        addressee=addressee("run", run_id), payload={"text": text},
        delivery="turn_boundary", disposition="settled",
        origin={"routine": routine, "run_id": run_id, "turn": turn}, ts=now_iso()))
