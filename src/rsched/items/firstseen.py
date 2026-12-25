"""When this instance FIRST SAW each maintenance item: `.control/item-first-seen.json`.

A finding's or decision's own date is its report's `generated`, which moves on every rewrite of
the report, so first sight is kept in a store no rewrite reaches. `stamp` only ever ADDS a key,
under a lock, so a recorded date never moves. The pass that creates the store witnessed nothing:
what it finds is recorded as `backfilled` and reads as a FLOOR ("this date or earlier") rather
than as a sighting. The store is no memo source — the serve path stamps and annotates per request.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import TypedDict

from rsched.core.ids import now_iso
from rsched.core.paths import atomic_write_json, file_lock, read_json

from .records import ITEM_ID_RE

FIRST_SEEN_FILE = "item-first-seen.json"

#: The two row fields, named once: `web/fleet/api_items` serves them, `docs/items.md`
#: specifies them and `static/views/messages/item-age.js` renders them.
STAMP_FIELD = "first_seen"
FLOOR_FIELD = "first_seen_or_earlier"


class FirstSeen(TypedDict):
    """The store as read: when stamping began, each id's stamp, and the ids that are floors."""

    epoch: str
    items: dict[str, str]
    backfilled: set[str]


def first_seen_path(routines_home: Path) -> Path:
    return Path(routines_home) / ".control" / FIRST_SEEN_FILE


def read_first_seen(routines_home: Path) -> FirstSeen:
    """The store. A key that is not an item id, or a value that is not a date string, is
    dropped on the way in, so no reader meets a junk key whatever the file holds.
    """
    data = read_json(first_seen_path(routines_home))
    if not isinstance(data, dict):
        return {"epoch": "", "items": {}, "backfilled": set()}
    raw = data.get("items")
    items: dict[str, str] = {}
    if isinstance(raw, dict):
        items = {str(k).upper(): v for k, v in raw.items()
                 if ITEM_ID_RE.match(str(k).upper()) and isinstance(v, str) and v.strip()}
    backfilled = {str(i).upper() for i in (data.get("backfilled") or [])
                  if ITEM_ID_RE.match(str(i).upper())}
    return {"epoch": str(data.get("epoch") or ""), "items": items, "backfilled": backfilled}


def stamp(routines_home: Path, item_ids: Iterable[str]) -> FirstSeen:
    """Record first sight of every id in `item_ids` the store does not hold yet, and return
    the store. A date already recorded is NEVER moved.

    Ids that are not item ids are filtered out rather than refused: the caller passes the
    index as it is, and a run summary's id is a run id by design, not a malformed item.
    """
    seen = sorted(i for i in {str(x).strip().upper() for x in item_ids} if ITEM_ID_RE.match(i))
    store = read_first_seen(routines_home)
    if not seen or all(i in store["items"] for i in seen):
        return store
    path = first_seen_path(routines_home)
    path.parent.mkdir(parents=True, exist_ok=True)
    with file_lock(path.with_suffix(".lock")):
        store = read_first_seen(routines_home)        # another writer may have won the lock
        ts = now_iso()
        first_pass = not store["epoch"]
        epoch = store["epoch"] or ts
        for item_id in seen:
            store["items"].setdefault(item_id, ts)
            if first_pass:
                # Floors are NAMED, never inferred from "stamped at or before the epoch":
                # stamps are second-resolution, so an item truly first seen inside the
                # epoch's own second would otherwise read as a floor it is not.
                store["backfilled"].add(item_id)
        atomic_write_json(path, {"epoch": epoch, "items": store["items"],
                                 "backfilled": sorted(store["backfilled"])})
        store["epoch"] = epoch
    return store


def row_stamp(row: dict, store: FirstSeen) -> tuple[str, bool]:
    """`(first_seen, or_earlier)` for one item row.

    A report and a run summary read their own `origin.ts` exactly: the ledger records when a
    report was filed and a summary's id is its run, and neither is ever rewritten. A finding
    or decision the instance watched arrive reads its stamp. A backfilled or unstamped one
    reads a floor: the earliest of the epoch and the row's own changelog traces, each of
    which proves the item existed by then. ISO strings compare as text — close enough across
    UTC offsets for an age read in days.
    """
    filed = str((row.get("origin") or {}).get("ts") or "")
    item_id = str(row.get("id") or "").strip().upper()
    if not ITEM_ID_RE.match(item_id):
        return filed, False                           # a summary: its origin IS its run
    if item_id.startswith("R") and filed:
        return filed, False                           # the ledger's own filing time
    recorded = store["items"].get(item_id, "")
    if recorded and item_id not in store["backfilled"]:
        return recorded, False                        # the instance watched this one arrive
    floor = recorded or store["epoch"]
    traces = [str(a.get("ts") or "") for a in (row.get("addressed") or []) if a.get("ts")]
    candidates = [c for c in (floor, *traces) if c]
    return (min(candidates) if candidates else ""), True


def annotate(rows: Iterable[dict], store: FirstSeen) -> None:
    """Attach the two stamp fields to every row, in place. The rows must be the caller's own
    copies — the serve path hands in what the memo deep-copied for it.
    """
    for row in rows:
        row[STAMP_FIELD], row[FLOOR_FIELD] = row_stamp(row, store)
