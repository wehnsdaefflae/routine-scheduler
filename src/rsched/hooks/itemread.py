"""The item records READ FROM THE HOOK STREAM — F945 step 3, "replace last" for findings.

`hooks/store.py` states the design as *wrap first, replace last*, and `hooks/reportread.py` is
what it looks like when a mechanism finishes: the report ledger's ~20 readers kept the name they
held and the file behind it became derived state nobody reads. Step 2 did the WRITE half for
findings and decisions — the hook is written first and `item-records.json` is folded from it.
This module is the READ half: the record of what this instance knows about an `F<n>` or `D<n>`
comes from `.control/hooks.jsonl` and nothing else.

**Why the file is still written, now that no read opens it.** Readers outside this engine: the
operator reads it by eye, and a routine's own script folds it. The same answer `reportread` gives
for `reports.jsonl`, for the same reason — one derivation, the old file's bytes unchanged.

**The one read that must NOT come from here, and it is the subtle half of this step.**
`item_records.observe` seeds the pre-stream history from the records the store already held
(`hooks/iteminv.seed_hooks`), and it decides to seed by finding no item row on the stream. A seed
read through this module would fold the stream, find it empty, and seed from... the empty fold —
so the 1,313 rows the store collected before the stream carried any of them would be gone at the
first observation after the cutover. The seed therefore keeps reading the FILE, under its own
name (`item_records.read_file_records`), and that asymmetry is the point rather than an oversight:
a backfill's whole job is to read what the stream does not yet know.

**Cost.** Measured on the live stores before this shape was chosen: the fold costs seconds over a
stream of tens of thousands of rows, most of it parsing, against tens of milliseconds for the
file read it replaces — so it is memoized behind the stream's own fingerprint, exactly as the
report fold is, and the two folds share that parse through the read models' memo. An unmemoized
fold per request would be a per-open cost that grows with how much the fleet talks.
"""

from __future__ import annotations

from pathlib import Path

from .itemproj import rebuild
from .store import hooks_path


def read_records(routines_home: Path) -> dict[str, dict]:
    """`{id: record}` folded from the stream — THE read, for every caller.

    Re-exported as `item_records.read_records`, which is the name its callers hold; it lives
    here because this module owns what is read. The record shape is `itemproj.record_of`'s and
    is unchanged by the cutover: `kind`, `entry` (the row verbatim), `report`, `seen`, `left`.

    The returned mapping is SHARED and must be treated as immutable — its one engine caller
    (the item index) builds new dicts from each record and mutates none.
    """
    from ..readmodels import memo

    return memo.memoized_shared(f"item-records:{routines_home}", [hooks_path(routines_home)],
                                lambda: rebuild(routines_home))
