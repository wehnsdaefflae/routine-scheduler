"""An item record read back AS the hook it was — the inverse of `hooks/itemproj`.

F945 step 2 makes the hook the SOURCE of every finding and decision the engine observes. The
records store predates the stream by a month and held 1,308 rows before the stream carried any
of them, so that history had to be carried over — and carrying it needs the projection read
backwards.

It is exact rather than approximate because `itemproj.record_of` is total over the store: every
record holds the same five keys, measured over the live file, and the id keeps the case the
store keyed it by. The round trip (`record_of(hook_of_record(id, record)) == record`) is what
keeps "the record store is a projection" a checked claim rather than a sentence.

Leniently, like `from_record` and for the same reason: this reads rows a store has been
collecting since November, whose `entry` is whatever self-audit wrote — a key that is a string
in one row and a list in the next, a `None` where another holds a date. The payload is carried
through verbatim rather than coerced, because the engine does not judge another routine's
ledger; it only has to be able to hand it back unchanged.
"""

from __future__ import annotations

from rsched.hooks.model import Hook

from .itemproj import entry_hook


def hook_of_record(item_id: str, record: dict) -> Hook:
    """The entry hook one `item-records.json` record IS.

    The id comes from the store's KEY rather than from the row, because the two differ by
    design: the store keys by the id upper-cased and the row keeps what was written.
    """
    record = record if isinstance(record, dict) else {}
    entry = record.get("entry")
    report = record.get("report")
    return entry_hook(item_id=str(item_id or ""), kind=str(record.get("kind") or ""),
                      entry=entry if isinstance(entry, dict) else {},
                      report=report if isinstance(report, dict) else {},
                      ts=str(record.get("seen") or ""), left=str(record.get("left") or ""))


def seed_hooks(records: dict[str, dict]) -> list[Hook]:
    """Every hook the EXISTING store implies, oldest observation first — the backfill's rows.

    One entry hook per record, and no `observed` row at all: an observation says which ids one
    particular report held, and that is exactly what the store never kept. Inventing one would
    stamp departures the stream never witnessed, so the departure a record already carries
    rides its own entry row instead (`itemproj.entry_hook`'s `left`).
    """
    records = records if isinstance(records, dict) else {}
    return [hook_of_record(item_id, record)
            for item_id, record in sorted(records.items(),
                                          key=lambda kv: str((kv[1] or {}).get("seen") or ""))]
