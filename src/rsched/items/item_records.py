"""Every finding and decision self-audit's `report.json` has EVER carried, kept after it leaves.

`report.json` is rewritten WHOLE by every self-audit run, and the item index used to treat
whatever that rewrite held as the whole set: a row left out was gone unless some changelog row
happened to name it. Measured 2026-11-05 over all 239 committed versions of the file: five rows
left it while still `open`/`in_progress` with no changelog row and no answer — F216, F217, F322,
F355 and F445 — and so vanished from every surface, the work they described unfinished and
unrecorded. 200 more left closed and kept no record either. The recipe's own sentence ("items
that drop out of the report keep their history through the changelog") was true only for the
items some release happened to name.

So the record of a row is kept HERE, not in the file the routine rewrites: the newest version of
every `F<n>`/`D<n>` row ever seen, with when it was last seen and when it left. The item index
(`readmodels/items`) builds an item from this record for every id the current report no longer
holds, with its last recorded status — so a row that leaves the report while live stays LIVE in
the index and in every count, and only a recorded status change (or a release naming it after it
left) ends it. Losing an item now takes an act, never an omission.

ONE writer: the daemon's `item_record_watch`, which observes the file whenever it changes. It is
derived state under `.control/`, never config, and holds no judgement of its own — what it keeps
is exactly what self-audit wrote, verbatim.

**And since F945 it is a PROJECTION, not a store.** Every mechanism this instance has — a
report, a reminder, an injection, a run-tree hand-back — is a row on one hook stream, and the
findings and decisions were the last facts kept in a store of their own. So the hook is written
first (`hooks/itemproj`) and the file below is folded from the stream, which is what makes "what
does this instance know about F945" a question with one place to ask it. The file's own shape is
unchanged, and the round trip between the two halves is pinned per record shape.

**Step 3 finished the cutover: the READ comes from the stream too** (`hooks/itemread`, which
`read_records` below is). The file is still written, because the operator reads it by eye and a
routine's script folds it — but no reading of this engine's opens it, with ONE deliberate
exception: the backfill that carries the pre-stream history needs what the stream does not yet
know, so `read_file_records` keeps that read under a name that says which it is.

**Step 4 took the last one: the report's own HEADER.** The Messages page shows it beside those
rows — which run wrote the report, when, since what, and its summary — and it was being read
straight off `audit/report.json` while the rows came from the stream. One surface, two sources,
and the file is rewritten WHOLE by a routine that may be mid-run, so the header could describe a
report the rows beside it did not come from. Every observation now stamps that provenance (which
gained `summary` for exactly this) and `read_header` folds the newest one. No reading of this
engine opens that file any more; the backfill's single read of `item-records.json` stands alone.
"""

from __future__ import annotations

import re
from pathlib import Path

from rsched.core.ids import now_iso
from rsched.core.paths import atomic_write_json, file_lock, read_json

from . import itemproj
from . import itemread as _itemread
from .iteminv import seed_hooks

#: The routine whose `report.json` holds every finding and decision, and whose triage holds the
#: untargeted reports. The ONE definition: every reader of that file imports it from here.
SELF_AUDIT_SLUG = "self-audit"
#: An item id — a finding, a decision or a report. Unbounded like the ledger's own
#: `reports.REPORT_ID_RE`: the report counter passed R2000 in its second month.
ITEM_ID_RE = re.compile(r"^[FDR]\d+$")
#: The two report.json arrays and the item type each holds.
KINDS = (("finding", "findings"), ("decision", "decisions"))

#: WHICH STATUSES MEAN WORK IS OWED lives with the projection now (`hooks/itemproj.LIVE`): a
#: departure is judged where the hook's disposition is derived, so one definition decides both.


def records_path(routines_home: Path) -> Path:
    return Path(routines_home) / ".control" / "item-records.json"


def read_file_records(routines_home: Path) -> dict[str, dict]:
    """`{id: record}` read from the FILE — for the backfill, and for nothing else.

    The seed below needs what the stream does not yet know, which is the one question this
    file can answer and the stream cannot (`hooks/itemread`'s docstring has the trap). Every
    other read goes through `read_records`.
    """
    data = read_json(records_path(routines_home))
    return data if isinstance(data, dict) else {}


def _rows(report: dict) -> dict[str, tuple[str, dict]]:
    rows: dict[str, tuple[str, dict]] = {}
    for kind, field in KINDS:
        for entry in report.get(field) or []:
            if isinstance(entry, dict) and (rid := str(entry.get("id") or "").strip().upper()):
                rows[rid] = (kind, entry)
    return rows


def observe(routines_home: Path, report: dict, *, at: str = "") -> list[str]:
    """Record every row of `report`, and stamp `left` on every recorded row it omits. Returns
    the ids that left WHILE LIVE in this observation — the ones the index now keeps alive.

    A report with no rows at all is not observed: an empty or half-written file is not a
    rewrite that dropped everything, and recording it as one would stamp 464 departures.

    The hooks go first and the file is written from what the stream then implies, which is what
    makes the stream the source rather than a mirror beside it (`hooks/itemproj`). The LOCK
    covers both halves: the fold is a read-modify-write of the stream's own tail, and two
    observations interleaving inside it would write a file neither of them computed.
    """
    rows = _rows(report)
    if not rows:
        return []
    at = at or now_iso()
    # The report's own PROVENANCE, carried on every observation. `summary` joined the three
    # others when the served header was cut over to the stream (F945 step 4): the header the
    # Messages page shows is exactly these four fields, so a provenance missing one would make
    # the stream unable to answer what the file answered, which is the only thing that could
    # make a cutover a loss rather than a unification.
    meta: dict[str, object] = {"run_id": str(report.get("run_id") or ""),
            "generated": str(report.get("generated") or ""),
            "since": report.get("since") if isinstance(report.get("since"), dict) else {},
            "summary": str(report.get("summary") or "")}
    path = records_path(routines_home)
    path.parent.mkdir(parents=True, exist_ok=True)
    with file_lock(path.with_suffix(".lock")):
        seed = tuple(seed_hooks(read_file_records(routines_home)))
        records, dropped = itemproj.observe(routines_home, rows=rows, report=meta, at=at,
                                            seed=seed)
        atomic_write_json(path, records)
    return sorted(dropped, key=lambda i: (i[0], int(i[1:]) if i[1:].isdigit() else 0))


#: THE READ, which since F945 step 3 belongs to the module that owns the stream
#: (`hooks/itemread.read_records` — the stream is its only source, and its docstring says why
#: this file is still written, and which single read may not come from there). Re-exported
#: because `item_records.read_records` is the name its callers hold, and moving the
#: responsibility rather than the name is what keeps the cutover to one module.
read_records = _itemread.read_records
#: And the report's own PROVENANCE, cut over the same way in step 4 — the header the Messages
#: page shows beside those rows. It was the last read of `audit/report.json` left in this
#: engine, so one surface no longer draws its rows from the stream and its header from a file
#: a routine may be rewriting.
read_header = _itemread.read_header
#: And the CURRENT REPORT itself, in the file's own shape — the reading that lets the last two
#: readers of `audit/report.json` (the deferral orphans and the Decisions ledger) take their
#: rows from the stream too, so no reading of this engine opens that file at all (F945 step 5).
read_report = _itemread.read_report
