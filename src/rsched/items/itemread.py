"""The item records READ FROM THE HOOK STREAM — F945 step 3, "replace last" for findings.

`hooks/store.py` states the design as *wrap first, replace last*, and
`messages/reports/reportread.py` is what it looks like when a mechanism finishes: the report
ledger's ~20 readers kept the name they held and the file behind it became derived state nobody
reads. Step 2 did the WRITE half for findings and decisions — the hook is written first and
`item-records.json` is folded from it. This module is the READ half: the record of what this
instance knows about an `F<n>` or `D<n>` comes from `.control/hooks.jsonl` and nothing else.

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

from rsched.hooks.store import hooks_path

from .itemproj import rebuild


def read_records(routines_home: Path) -> dict[str, dict]:
    """`{id: record}` folded from the stream — THE read, for every caller.

    Re-exported as `item_records.read_records`, which is the name its callers hold; it lives
    here because this module owns what is read. The record shape is `itemproj.record_of`'s and
    is unchanged by the cutover: `kind`, `entry` (the row verbatim), `report`, `seen`, `left`.

    The returned mapping is SHARED and must be treated as immutable — its one engine caller
    (the item index) builds new dicts from each record and mutates none.
    """
    from rsched.core import memo

    return memo.memoized_shared(f"item-records:{routines_home}", [hooks_path(routines_home)],
                                lambda: rebuild(routines_home))


def read_report(routines_home: Path) -> dict:
    """The CURRENT report, folded from the stream, in `report.json`'s own shape.

    The last two readers of that file wanted exactly this and nothing more — the rows the
    newest observation still carried, under `findings` and `decisions`, plus the provenance.
    Giving them one reading rather than two cutovers is what keeps the one-writer shape from
    growing a second definition of "the current report": a record WITHOUT a `left` stamp is
    what the item index already means by current (`readmodels/items/items.py`), so this reuses that
    definition instead of restating it.

    Shape, not similarity: the two callers pass what they get here straight into logic written
    against the file, so the keys are the file's keys. `{}` when the stream knows of no
    observation — a caller that read the file got `{}` from a missing one and behaves the same.
    """
    records = read_records(routines_home)
    report: dict = {"findings": [], "decisions": []}
    for record in records.values():
        if not isinstance(record, dict) or record.get("left"):
            continue
        entry = record.get("entry")
        field = "findings" if str(record.get("kind") or "") == "finding" else "decisions"
        if isinstance(entry, dict):
            report[field].append(dict(entry))
    if not report["findings"] and not report["decisions"]:
        return {}
    # `generated` is what a caller COMPARES against (an answered-marker timestamp), so it has
    # to be the provenance of the observation these rows came from, never the time of this read.
    return {**(read_header(routines_home) or {}), **report}


def read_header(routines_home: Path) -> dict | None:
    """The report's own PROVENANCE from the stream — `run_id`, `generated`, `since`, `summary`
    — or None when the stream knows of no observation yet.

    THE LAST DIRECT READ of `audit/report.json` in this engine (F945 step 4). The Messages page
    shows this header beside the items, and it was being read straight off the file while the
    rows beside it came from the stream: one surface, two sources, which is exactly the
    divergence this unification exists to end — and the file is rewritten whole by a routine
    that may be mid-run, so the header could describe a report the rows did not come from.

    Every observation stamps its provenance onto every row it sees (`item_records.observe`), so
    the NEWEST `seen` is the newest observation and its provenance is the current header. No
    extra pass over the stream: it reads the fold every other item surface already memoizes.
    """
    records = read_records(routines_home)
    newest: dict | None = None
    newest_seen = ""
    for record in records.values():
        seen = str(record.get("seen") or "")
        if seen >= newest_seen and isinstance(record.get("report"), dict):
            newest, newest_seen = dict(record["report"]), seen
    if newest is None:
        return None
    return {"run_id": str(newest.get("run_id") or ""),
            "generated": str(newest.get("generated") or ""),
            "since": newest.get("since") if isinstance(newest.get("since"), dict) else {},
            "summary": str(newest.get("summary") or "")}
