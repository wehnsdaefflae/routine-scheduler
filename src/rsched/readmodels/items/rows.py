"""The item row of a FINDING or DECISION, from its last recorded entry or from the changelog
alone (docs/items.md is the spec; a report's row is `rsched/items/reports.py`).

A row self-audit's rewrite left out is built from its last record with its last recorded
status, so one dropped while live stays live. Only a recorded status ends it, or a changelog row
that addressed it AFTER it left. No status is ever recovered from title or detail prose.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from rsched.core.stamps import instant
from rsched.items.records import LIVE, SELF_AUDIT_SLUG
from rsched.items.reports import refs

#: The status of a closed item whose fix did not hold (`recurrence`).
RECURRED = "recurred"

#: The status vocabulary. `unknown` is the absence of a recorded status, not a state an item is
#: put into.
STATUSES = (*LIVE, "addressed", "settled", "dropped", RECURRED, "unknown")

TYPE_BY_PREFIX = {"F": "finding", "D": "decision", "R": "report"}


@dataclass(frozen=True)
class Trail:
    """What the records beside the item store say about items, each map keyed by item id."""

    #: The changelog entries that addressed an item, newest first.
    addressed: dict[str, list[dict]] = field(default_factory=dict)
    #: When the user durably answered a decision.
    answered: dict[str, str] = field(default_factory=dict)
    #: What he chose, for an answer whose message is still queued.
    answer_words: dict[str, str] = field(default_factory=dict)


def moment(stamp: object) -> datetime:
    """`stamp` as a sort key: its instant, or the earliest moment when it names none. Stamps
    carry different offsets, so ordering them as text misorders them.
    """
    return instant(stamp) or datetime.min.replace(tzinfo=UTC)


def _status(entry: dict) -> str:
    """The entry's own status when it is in the vocabulary. Any other value is a data error and
    reads `unknown`; no synonym is translated here.
    """
    raw = str(entry.get("status") or "").strip().lower()
    return raw if raw in STATUSES else "unknown"


def evidence_list(value: object) -> list[str]:
    """A finding's `evidence` as the LIST of citations the item shape declares. The ledger is
    hand-written, so a string is taken as ONE citation, never iterated into its characters.
    """
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, dict):
        return [f"{k}: {v}" for k, v in value.items()]
    if isinstance(value, list | tuple):
        return [str(e) for e in value if str(e).strip()]
    return [] if value is None else [str(value)]


def _entry_item(item_id: str, kind: str, entry: dict, report: dict, trail: Trail) -> dict:
    """The item one report entry IS, `report` being the provenance of the observation that saw
    it. The recorded status wins over an answered marker: `settled` means the item is dealt
    with, while an answered decision may still have its work outstanding.
    """
    title, detail = str(entry.get("title") or ""), str(entry.get("detail") or "")
    marker = trail.answered.get(item_id, "")
    status = _status(entry)
    if status == "unknown" and kind == "decision" and marker:
        status = "settled"
    since = report.get("since")
    commit = since.get("commit") if isinstance(since, dict) else ""
    item = {
        "id": item_id, "type": kind, "status": status, "title": title, "detail": detail,
        "origin": {"routine": SELF_AUDIT_SLUG, "run_id": str(report.get("run_id") or ""),
                   "ts": str(report.get("generated") or ""), "commit": str(commit or "")},
        "addressed": trail.addressed.get(item_id, []), "evidence": [],
        "refs": refs(item_id, title, detail),
        "archive_only": False, "owner": str(entry.get("owner") or "").strip(),
    }
    if kind == "finding":
        item["severity"] = str(entry.get("severity") or "")
        item["evidence"] = evidence_list(entry.get("evidence"))
    else:
        item["options"] = [str(o) for o in (entry.get("options") or [])]
        item["resolution"] = str(entry.get("resolution") or "")
        if not item["resolution"] and marker:
            # Self-audit words the resolution on its next run; until then the answer itself is
            # what was decided, and an empty resolution would say nothing was.
            item["resolution"] = trail.answer_words.get(item_id) or f"answered {marker}"
    return item


def recorded_item(item_id: str, record: dict, trail: Trail) -> dict:
    """The item one stored record (`items.records.read_records`) describes.

    A record whose row LEFT the report also carries `left_report`, when the report omitted it,
    and follows the archive rule: a changelog row addresses it when the record has no status, or
    when a live one was addressed after it left. A row the report still holds never does.
    """
    kind = record["kind"] or TYPE_BY_PREFIX.get(item_id[:1], "finding")
    item = _entry_item(item_id, kind, record["entry"], record["report"], trail)
    if not record["left"]:
        return item
    item["left_report"] = record["left"]
    left = instant(record["left"])
    released_since = left is not None and any(
        moment(entry["ts"]) > left for entry in item["addressed"])
    if (item["status"] == "unknown" and item["addressed"]) or (
            item["status"] in LIVE and released_since):
        item["status"] = "addressed"
    return item


def archive_item(item_id: str, trail: Trail) -> dict:
    """An item no store holds a record of: it survives through the changelog or an answered
    marker alone, and carries no prose. Its origin is the EARLIEST linked row — the first trace
    of it, not necessarily the moment it was raised.
    """
    kind = TYPE_BY_PREFIX[item_id[:1]]
    addressed = trail.addressed.get(item_id, [])
    first = addressed[-1] if addressed else {}
    marker = trail.answered.get(item_id, "")
    item = {
        "id": item_id, "type": kind,
        "status": "settled" if (kind == "decision" and marker)
                  else "addressed" if addressed else "unknown",
        "title": "", "detail": "",
        "origin": {"routine": SELF_AUDIT_SLUG, "run_id": str(first.get("run_id") or ""),
                   "ts": str(first.get("ts") or marker),
                   "commit": str(first.get("commit") or "")},
        "addressed": addressed, "evidence": [], "refs": [], "archive_only": True,
    }
    if kind == "finding":
        item["severity"] = ""
    elif kind == "decision":
        item.update(options=[], resolution="")
    else:
        item.update(to="", delivered={}, retracted={}, superseded={}, supersedes=[],
                    answers="", answered_by="", closes=False)
    return item
