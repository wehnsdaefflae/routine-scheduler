"""Which closed items CAME BACK — the `recurred` status (D262, docs/items.md).

A change contract may name the ledger items its change closes (`changecontracts`, `items`).
Once the contract is scored (`readmodels/change_contracts.score`) its targeted signature has a
reading after the change: when that reading says the fix did not hold, every item the contract
names has recurred. That is a measurement about the signature the change's own proposer chose,
never a reading of the item's prose (which docs/items.md forbids).

A target says the fix did not hold when it REGRESSED (moved the other way), or when a friction
or health signature the change aimed at is still PRESENT after it with no movement — a share
above zero on the after side. A `no_effect` that reads zero on both sides is a signature that
never occurred, which is no recurrence; an `underexposed` contract has not been measured yet.
"""

from __future__ import annotations

from pathlib import Path

from rsched.changecontracts import contract_path
from rsched.core.paths import read_jsonl
from rsched.measures import change_contracts
from rsched.runs.usage_stream import stream_path

#: The status a closed item takes when its fix's own contract says the signature came back.
RECURRED = "recurred"
#: Only an item recorded closed can recur; a live one is still being worked.
CLOSED = ("addressed", "settled")
#: The target kinds whose after-reading is a SHARE of runs carrying the signature.
PRESENCE_KINDS = ("friction", "health")


def came_back(target: dict) -> bool:
    """Did this scored target read the fix as not holding? (module docstring)"""
    if target.get("verdict") == "regressed":
        return True
    kind = str(target.get("target") or "").partition(":")[0]
    return (target.get("verdict") == "no_effect" and kind in PRESENCE_KINDS
            and float(target.get("after") or 0) > 0)


def _naming(routines_home: Path) -> list[Path]:
    """The routine dirs whose contract file names at least one item."""
    home = Path(routines_home)
    if not home.is_dir():
        return []
    return [d for d in sorted(home.iterdir()) if (path := contract_path(d)).is_file()
            and any(r.get("items") for r in read_jsonl(path))]


def source_paths(routines_home: Path) -> list[Path]:
    """What a recurrence reading depends on — the item index's memo fingerprint adds these:
    each contract file that names an item and, when there is one, the usage stream the scores
    read. A fleet with no such contract adds nothing.
    """
    naming = _naming(routines_home)
    return [*(contract_path(d) for d in naming),
            *([stream_path(Path(routines_home))] if naming else [])]


def recurrences(routines_home: Path) -> dict[str, dict]:
    """`{item id: what says it came back}` over every routine's contracts that name items.

    Only routines whose contract file names an item are scored, so a fleet with no such
    contract costs one directory listing and a read of each contract file.
    """
    home = Path(routines_home)
    out: dict[str, dict] = {}
    for routine_dir in _naming(home):
        for contract in change_contracts.score(home, routine_dir.name)["contracts"]:
            back = [t["target"] for t in contract.get("targets_scored") or [] if came_back(t)]
            for item_id in contract.get("items") or [] if back else []:
                out.setdefault(str(item_id), {"routine": routine_dir.name,
                                              "change": contract["change"],
                                              "contract_verdict": contract["verdict"],
                                              "targets": back, "ts": contract.get("ts", "")})
    return out


def apply(items: dict[str, dict], routines_home: Path) -> None:
    """Mark every CLOSED item a scored contract says came back `recurred`, in place, with the
    evidence beside it (`recurred`).
    """
    for item_id, why in recurrences(routines_home).items():
        item = items.get(item_id)
        if item is not None and item.get("status") in CLOSED:
            item["status"] = RECURRED
            item["recurred"] = why
