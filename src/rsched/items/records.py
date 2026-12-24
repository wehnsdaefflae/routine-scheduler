"""The record of every finding and decision self-audit's report has ever carried.

`audit/report.json` is rewritten whole by every self-audit run, so a row a rewrite leaves out
would be gone. Each observation of that file is written to the hook stream — an `entry` row per
new or changed row, one `observed` row naming the ids the report held — and an item's record is
the FOLD of those rows: its newest row, when it was last seen, when it left. The stream is the
only source this engine reads; `.control/item-records.json` is the same fold written out for
readers outside it, and is read back only to carry over what predates the stream.
"""

from __future__ import annotations

import re
from pathlib import Path

from rsched.core import memo
from rsched.core.ids import now_iso
from rsched.core.paths import atomic_write_json, file_lock, read_json
from rsched.hooks import store as hookstore
from rsched.hooks.model import Hook, addressee

#: The routine whose `report.json` holds every finding and decision, and whose triage holds the
#: untargeted reports. The one definition: every reader of that file imports it from here.
SELF_AUDIT_SLUG = "self-audit"
#: An item id — a finding, a decision or a report. No digit ceiling: the counters are unbounded.
ITEM_ID_RE = re.compile(r"^[FDR]\d+$")
#: The item kinds, each with the `report.json` array that holds it.
KINDS = (("finding", "findings"), ("decision", "decisions"))

#: The hook source of every row this module writes and folds.
SOURCE = "item"
#: The payload event of the one row that is about a REPORT rather than about one id.
OBSERVED = "observed"
#: The statuses that mean work is still owed. A live row's hook stays `open`, so a reader of the
#: stream can fold items and reports by what is outstanding without knowing the status words.
LIVE = ("open", "in_progress")


def records_path(routines_home: Path) -> Path:
    return Path(routines_home) / ".control" / "item-records.json"


# ── an item as a hook ─────────────────────────────────────────────────────────────────────

def _who(entry: dict) -> str:
    """The addressee of one item row: its owner, the operator, or triage when it names none."""
    owner = str((entry or {}).get("owner") or "").strip()
    if not owner:
        return addressee("triage")
    return addressee("operator") if owner == "operator" else addressee("routine", owner)


def entry_hook(*, item_id: str, kind: str, entry: dict, report: dict, ts: str = "",
               left: str = "") -> Hook:
    """The hook one finding or decision IS, carrying the row verbatim.

    `item_id` is the record's KEY, not the row's own id: the key is upper-cased and the row
    keeps the case it was written in, so taking it from the caller keeps `record_of` an exact
    inverse. `left` is carried only for a row that had already departed when the stream was
    seeded; a live observation never writes it, because a departure is a fact about the report
    that omitted the row.
    """
    payload: dict = {"kind": str(kind or ""), "entry": dict(entry or {}),
                     "report": dict(report or {})}
    if left:
        payload["left"] = left
    status = str((entry or {}).get("status") or "").strip().lower()
    run_id = str((report or {}).get("run_id") or "")
    return Hook(id=str(item_id), source=SOURCE, trigger={"kind": "send"},
                addressee=_who(entry), payload=payload, delivery="next_prompt",
                disposition="open" if status in LIVE else "settled",
                origin={"routine": run_id.partition(":")[0], "run_id": run_id},
                ts=ts or now_iso())


def observed_hook(*, ids: list[str], report: dict, ts: str = "") -> Hook:
    """The hook one OBSERVATION of the report is: which ids it held, and whose run wrote it.

    Addressed to triage and `settled`: it is a fact about the ledger, not freight anyone owes
    a reply to.
    """
    return Hook(id="", source=SOURCE, trigger={"kind": "send"}, addressee=addressee("triage"),
                payload={"event": OBSERVED, "ids": [str(i) for i in ids],
                         "report": dict(report or {})},
                delivery="next_prompt", disposition="settled",
                origin={"run_id": str((report or {}).get("run_id") or "")},
                ts=ts or now_iso())


def record_of(hook: Hook) -> dict:
    """The record one ENTRY hook implies, in the key order `item-records.json` is written in."""
    p = dict(hook.payload)
    return {"kind": str(p.get("kind") or ""), "entry": dict(p.get("entry") or {}),
            "report": dict(p.get("report") or {}), "seen": hook.ts,
            "left": str(p.get("left") or "")}


def hook_of_record(item_id: str, record: dict) -> Hook:
    """The entry hook one stored record IS — the exact inverse of `record_of`.

    The payload is carried through verbatim, never coerced: `entry` is whatever self-audit
    wrote, and the engine only has to hand another routine's ledger back unchanged.
    """
    record = record if isinstance(record, dict) else {}
    entry = record.get("entry")
    report = record.get("report")
    return entry_hook(item_id=str(item_id or ""), kind=str(record.get("kind") or ""),
                      entry=entry if isinstance(entry, dict) else {},
                      report=report if isinstance(report, dict) else {},
                      ts=str(record.get("seen") or ""), left=str(record.get("left") or ""))


# ── the fold ──────────────────────────────────────────────────────────────────────────────

def _apply(records: dict[str, dict], hook: Hook) -> list[str]:
    """Apply ONE item hook to the records map in place; return the ids that left WHILE LIVE.

    The one implementation of the fold, shared by the reader and the writer so the two cannot
    disagree. An `observed` row is where a record's derived facts come from: every id the
    report held is seen now (and a departure stamp it carried is cleared — a row that returns
    has not left), and every recorded row the report omitted gets its first departure stamped.
    """
    if hook.payload.get("event") != OBSERVED:
        if hook.id:
            records[hook.id] = record_of(hook)
        return []
    ids = {str(i) for i in (hook.payload.get("ids") or ())}
    if not ids:
        return []                 # an empty or half-written report is not a mass departure
    report = dict(hook.payload.get("report") or {})
    dropped: list[str] = []
    for item_id, record in records.items():
        if item_id in ids:
            record["report"], record["seen"], record["left"] = report, hook.ts, ""
        elif not record.get("left"):
            record["left"] = hook.ts
            if str((record.get("entry") or {}).get("status") or "").strip().lower() in LIVE:
                dropped.append(item_id)
    return dropped


def rebuild(routines_home: Path) -> dict[str, dict]:
    """`{id: record}`, folded from the hook stream alone."""
    records: dict[str, dict] = {}
    for hook in hookstore.read_hooks(routines_home):
        if hook.source == SOURCE:
            _apply(records, hook)
    return records


# ── observing a report ────────────────────────────────────────────────────────────────────

def read_file_records(routines_home: Path) -> dict[str, dict]:
    """`{id: record}` read from the FILE — for the seed below, and for nothing else.

    The seed needs what the stream does not yet know, the one question the file can answer
    and the stream cannot. Every other read is `read_records`.
    """
    data = read_json(records_path(routines_home))
    return data if isinstance(data, dict) else {}


def seed_hooks(records: dict[str, dict]) -> list[Hook]:
    """Every hook an existing record file implies, oldest observation first.

    One entry hook per record and no `observed` row: an observation says which ids one report
    held, which the file never kept, so a departure a record already carries rides its own
    entry row (`entry_hook`'s `left`) rather than being re-derived from an invented one.
    """
    records = records if isinstance(records, dict) else {}
    return [hook_of_record(item_id, record)
            for item_id, record in sorted(records.items(),
                                          key=lambda kv: str((kv[1] or {}).get("seen") or ""))]


def _rows(report: dict) -> dict[str, tuple[str, dict]]:
    """`{ID: (kind, row)}` for every finding and decision the report holds."""
    rows: dict[str, tuple[str, dict]] = {}
    for kind, field in KINDS:
        for entry in report.get(field) or []:
            if isinstance(entry, dict) and (rid := str(entry.get("id") or "").strip().upper()):
                rows[rid] = (kind, entry)
    return rows


def _provenance(report: dict) -> dict[str, object]:
    """The four header fields every observation carries; `read_header` serves exactly these."""
    return {"run_id": str(report.get("run_id") or ""),
            "generated": str(report.get("generated") or ""),
            "since": report.get("since") if isinstance(report.get("since"), dict) else {},
            "summary": str(report.get("summary") or "")}


def observe(routines_home: Path, report: dict, *, at: str = "") -> list[str]:
    """Record every row of `report` and stamp `left` on every recorded row it omits. Returns
    the ids that left WHILE LIVE in this observation, in id order.

    A report with no rows is not observed: an empty or half-written file is not a rewrite that
    dropped everything. Only a row the stream does not already imply is written whole — the
    `observed` row carries the rest in a few bytes per id, which keeps a nightly rewrite of an
    unchanged ledger from growing the stream by the ledger.
    """
    rows = _rows(report)
    if not rows:
        return []
    at = at or now_iso()
    meta = _provenance(report)
    path = records_path(routines_home)
    path.parent.mkdir(parents=True, exist_ok=True)
    # One lock over both halves: the hooks extend the fold of the stream's own tail and the
    # file is written from the result, so two interleaved observations would write a file
    # neither of them computed.
    with file_lock(path.with_suffix(".lock")):
        records = rebuild(routines_home)
        # A stream holding no item row yet is seeded from the record file, once.
        hooks = seed_hooks(read_file_records(routines_home)) if not records else []
        hooks += [entry_hook(item_id=item_id, kind=kind, entry=entry, report=meta, ts=at)
                  for item_id, (kind, entry) in rows.items()
                  if (old := records.get(item_id)) is None
                  or old.get("kind") != kind or old.get("entry") != entry]
        hooks.append(observed_hook(ids=sorted(rows), report=meta, ts=at))
        dropped: list[str] = []
        for hook in hooks:
            # The stream first, and a failed write raises: the file never moves ahead of its
            # source. Each hook is applied to the map it was appended after, never read back.
            hookstore.write(routines_home, hook)
            dropped += _apply(records, hook)
        atomic_write_json(path, records)
    return sorted(dropped, key=lambda i: (i[0], int(i[1:]) if i[1:].isdigit() else 0))


# ── reading ───────────────────────────────────────────────────────────────────────────────

def read_records(routines_home: Path) -> dict[str, dict]:
    """`{id: record}` folded from the stream — THE read, memoized on the stream's fingerprint.

    Each record is `{kind, entry, report, seen, left}` with `entry` the row verbatim. The
    returned mapping is SHARED between callers and must be treated as immutable.
    """
    return memo.memoized_shared(f"item-records:{routines_home}",
                                [hookstore.hooks_path(routines_home)],
                                lambda: rebuild(routines_home))


def read_header(routines_home: Path) -> dict | None:
    """The current report's provenance — `run_id`, `generated`, `since`, `summary` — or None
    when the stream knows of no observation.

    Every observation stamps its provenance onto every row it sees, so the newest `seen` is
    the newest observation. The fields are normalized on the way out too: the stream is
    append-only history, and a row not written by `observe` must still reach the page whole.
    """
    newest: dict | None = None
    newest_seen = ""
    for record in read_records(routines_home).values():
        seen = str(record.get("seen") or "")
        if seen >= newest_seen and isinstance(record.get("report"), dict):
            newest, newest_seen = dict(record["report"]), seen
    return None if newest is None else _provenance(newest)


def read_report(routines_home: Path) -> dict:
    """The CURRENT report in `report.json`'s own shape: the rows the newest observation still
    carried under `findings` and `decisions`, plus its provenance. `{}` when there is none.

    A record without a `left` stamp is what the item index means by current, so this reuses
    that definition. `generated` is the observation's own, never the time of this read: a
    caller compares it against other stamps.
    """
    report: dict = {"findings": [], "decisions": []}
    for record in read_records(routines_home).values():
        if not isinstance(record, dict) or record.get("left"):
            continue
        entry = record.get("entry")
        field = "findings" if str(record.get("kind") or "") == "finding" else "decisions"
        if isinstance(entry, dict):
            report[field].append(dict(entry))
    if not report["findings"] and not report["decisions"]:
        return {}
    return {**(read_header(routines_home) or {}), **report}
