"""The maintenance-item index: every finding (`F<n>`), decision (`D<n>`) and report (`R<n>`) the
scheduler carries, merged into one list of rows (docs/items.md is the spec).

Items are read from the HOOK STREAM alone, never from the files projected out of it, so one page
cannot draw its halves from two versions of a ledger. The changelog and the answered markers only
add to a recorded item, or stand in for one no record ever held. Nothing here writes; the merge
is memoized on its sources' stat fingerprint.
"""

from __future__ import annotations

from pathlib import Path

from rsched.core import memo
from rsched.core.paths import read_json
from rsched.hooks.store import hooks_path
from rsched.items.records import read_records, records_path
from rsched.items.reports import event_stamp, report_row_item, resolved_carriers
from rsched.messages import audit_feedback
from rsched.messages.reports.ledger import read_reports, reports_path

from . import changelog, recurrence
from .rows import TYPE_BY_PREFIX, Trail, archive_item, moment, recorded_item


def source_paths(routine_dir: Path, routines_home: Path) -> list[Path]:
    """Everything whose change moves the index — its memo fingerprint.

    The hook stream is what the item reads open; its projections are listed beside it because a
    change to either is a change to what the index reports. The audit INBOX is here because a
    queued answer message carries what the user chose.
    """
    audit = routine_dir / "audit"
    return [audit / "report.json", audit / "changelog.jsonl",
            audit / "decisions-answered.json", routine_dir / "inbox",
            reports_path(routines_home), records_path(routines_home),
            hooks_path(routines_home), *recurrence.source_paths(routines_home)]


def build(routine_dir: Path, routines_home: Path) -> dict:
    """The merged index: `{"items": [...]}`, newest origin first. `routine_dir` is self-audit's.
    The rows are the caller's own copies.
    """
    return memo.memoized(f"items:{routine_dir}", source_paths(routine_dir, routines_home),
                         lambda: _build(routine_dir, routines_home))


def _build(routine_dir: Path, routines_home: Path) -> dict:
    trail = _trail(routine_dir)
    items = {item_id: recorded_item(item_id, record, trail)
             for item_id, record in read_records(routines_home).items()}
    items.update(_report_items(read_reports(reports_path(routines_home)), trail.addressed))
    for item_id in [*trail.addressed, *trail.answered]:
        if item_id not in items and item_id[:1] in TYPE_BY_PREFIX:
            items[item_id] = archive_item(item_id, trail)
    recurrence.apply(items, routines_home)
    return {"items": sorted(items.values(), key=_sort_key, reverse=True)}


def _sort_key(item: dict) -> tuple:
    """By origin, and within one moment by the item's number."""
    digits = "".join(c for c in item["id"] if c.isdigit())
    return (moment(item["origin"]["ts"]), int(digits or 0))


def _trail(routine_dir: Path) -> Trail:
    audit = routine_dir / "audit"
    answered = read_json(audit / "decisions-answered.json")
    return Trail(
        addressed=changelog.addressed_by_id(changelog.read(audit / "changelog.jsonl")),
        answered={item_id: str(marker or "") for raw, marker in answered.items()
                  if (item_id := str(raw).strip().upper())}
        if isinstance(answered, dict) else {},
        answer_words=audit_feedback.queued_answer_words(routine_dir))


def _report_items(rows: list[dict], addressed: dict[str, list[dict]]) -> dict[str, dict]:
    """Every report of the folded ledger as an item, by id.

    A SUPERSEDED row reads its thread's status, so the rows that took others over are shaped
    first: resolving a fold in place would make a status depend on ledger order.
    """
    closed_by = _closed_by(rows)
    by_id = {item_id: row for row in rows
             if (item_id := str(row.get("id") or "").strip().upper())}
    folded = {item_id: row for item_id, row in by_id.items() if event_stamp(row, "superseded")}
    items = {item_id: report_row_item(row, addressed.get(item_id, []), closed_by, {})
             for item_id, row in by_id.items() if item_id not in folded}
    threads = resolved_carriers(rows, {item_id: item["status"]
                                       for item_id, item in items.items()})
    return items | {item_id: report_row_item(row, addressed.get(item_id, []), closed_by, threads)
                    for item_id, row in folded.items()}


def _closed_by(rows: list[dict]) -> dict[str, str]:
    """Report id → the reply that disposed of it, through `answers` (one exchange) or `settles`
    (every row it finishes). The FIRST settlement wins, and a retracted reply settles nothing.
    """
    closed: dict[str, str] = {}
    for row in rows:
        if row.get("retracted"):
            continue
        for raw in (row.get("answers") or "", *(row.get("settles") or [])):
            if settled_id := str(raw).strip().upper():
                closed.setdefault(settled_id, str(row.get("id") or ""))
    return closed
