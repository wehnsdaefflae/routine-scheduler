"""Which closed items CAME BACK — the `recurred` status (docs/items.md).

A change contract may name the ledger items its change closes. Once it is scored, a targeted
signature that reads as not fixed means every item it names has recurred: a measurement of the
signature the change's own proposer chose, never a reading of an item's prose.
"""

from __future__ import annotations

from pathlib import Path

from rsched.core.paths import read_jsonl
from rsched.health.stream import stream_path as health_path
from rsched.measures.changes import contracts
from rsched.measures.changes.contract_record import contract_path
from rsched.runs.usage_stream import stream_path as usage_path

from .rows import RECURRED

#: The statuses an item can recur from: a live one is still being worked, a dropped one was
#: never fixed.
_FIXED = ("addressed", "settled")
#: The target kinds whose after-reading is a SHARE of runs carrying the signature.
_PRESENCE_KINDS = ("friction", "health")


def _came_back(target: dict) -> bool:
    """Does this scored target say the fix did not hold? It regressed, or a presence signature
    is unmoved and still occurs. One reading zero on both sides never occurred at all.
    """
    if target.get("verdict") == "regressed":
        return True
    kind = str(target.get("target") or "").partition(":")[0]
    return (target.get("verdict") == "no_effect" and kind in _PRESENCE_KINDS
            and float(target.get("after") or 0) > 0)


def _naming(routines_home: Path) -> list[Path]:
    """The routine dirs whose contract file names at least one item."""
    if not routines_home.is_dir():
        return []
    return [d for d in sorted(routines_home.iterdir()) if (path := contract_path(d)).is_file()
            and any(r.get("items") for r in read_jsonl(path))]


def source_paths(routines_home: Path) -> list[Path]:
    """What a recurrence reading depends on: each contract file that names an item, and the
    usage and health streams its score reads. A fleet with no such contract adds nothing.
    """
    naming = [contract_path(d) for d in _naming(routines_home)]
    return [*naming, usage_path(routines_home), health_path(routines_home)] if naming else []


def _recurrences(routines_home: Path) -> dict[str, dict]:
    """Item id → the evidence that it came back, over every contract that names items. The
    first routine's newest contract to say so wins.
    """
    out: dict[str, dict] = {}
    for routine_dir in _naming(routines_home):
        for contract in contracts.score(routines_home, routine_dir.name)["contracts"]:
            back = [t["target"] for t in contract["targets_scored"] if _came_back(t)]
            if not back:
                continue
            for item_id in contract.get("items") or []:
                out.setdefault(str(item_id), {"routine": routine_dir.name,
                                              "change": contract["change"],
                                              "contract_verdict": contract["verdict"],
                                              "targets": back, "ts": contract.get("ts", "")})
    return out


def apply(items: dict[str, dict], routines_home: Path) -> None:
    """Mark every closed item that came back `recurred`, in place, with the evidence beside it
    under the same key.
    """
    for item_id, why in _recurrences(routines_home).items():
        item = items.get(item_id)
        if item is not None and item["status"] in _FIXED:
            item["status"] = RECURRED
            item["recurred"] = why
