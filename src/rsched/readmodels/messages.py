"""One routine's messages, folded from the stores that hold them into its page's four folders:

    inbox     what waits for its next run: `inbox/msg-*.json`, editable while it waits
    read      what its runs consumed: `runs/<ts>/consumed/msg-*.json`
    outbox    the reports it addressed to another routine that no run has taken yet; a retracted
              one leaves the folder, being neither waiting nor consumed
    received  those the recipient has consumed

`answer-*` files stay out: a question's answer belongs to the Decisions page's record.
docs/messages.md says what may be written per folder; nothing here writes.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from rsched.core.paths import read_json
from rsched.core.stamps import instant
from rsched.messages.inbox import optional_freight
from rsched.messages.reports.ledger import read_reports, reports_path

#: The most rows of the read folder served, newest first: it is history.
READ_CAP = 50
_UNDATED = datetime.min.replace(tzinfo=UTC)


def _msg_row(path: Path, *, folder: str, editable: bool, run_ts: str = "") -> dict:
    rec = read_json(path)
    rec = rec if isinstance(rec, dict) else {}
    return {"folder": folder, "file": path.name, "ts": str(rec.get("ts") or ""),
            "text": str(rec.get("text") or ""),
            "from": str(rec.get("from") or rec.get("source") or rec.get("via") or "user"),
            # Attachments ride a consumed row too: the message moves, its files never do.
            **optional_freight(rec),
            **({"run_ts": run_ts} if run_ts else {}),
            "editable": editable}


def _newest_first(rows: list[dict]) -> list[dict]:
    """Newest first by the moment each message names. A filename is no clock: the keyed ones
    (`msg-rep-<id>`, `msg-bg-<task>`) sort after every timestamped one, however old.
    """
    return sorted(rows, key=lambda r: instant(r["ts"]) or _UNDATED, reverse=True)


def _report_row(row: dict, *, folder: str) -> dict:
    return {"folder": folder, "report": row.get("id"), "ts": str(row.get("ts") or ""),
            "to": str(row.get("target") or ""), "title": str(row.get("title") or ""),
            "text": str(row.get("detail") or ""),
            **({"delivered": row["delivered"]} if row.get("delivered") else {}),
            # a later report took this row over: say where to read the thread now
            **({"superseded": row["superseded"]} if row.get("superseded") else {}),
            "editable": False}


def build(routine_dir: Path, routines_home: Path) -> dict:
    """The four folders for one routine, each newest-first."""
    slug = routine_dir.name
    inbox = _newest_first([_msg_row(p, folder="inbox", editable=True)
                           for p in sorted((routine_dir / "inbox").glob("msg-*.json"))])
    read: list[dict] = []
    runs_dir = routine_dir / "runs"
    for run in sorted(runs_dir.iterdir(), reverse=True) if runs_dir.is_dir() else []:
        read.extend(_newest_first([_msg_row(p, folder="read", editable=False, run_ts=run.name)
                                   for p in sorted((run / "consumed").glob("msg-*.json"))]))
        if len(read) >= READ_CAP:
            break
    read = read[:READ_CAP]
    outbox: list[dict] = []
    received: list[dict] = []
    for row in read_reports(reports_path(routines_home)):
        if row.get("routine") != slug or not row.get("target"):
            continue
        if row.get("delivered"):
            received.append(_report_row(row, folder="received"))
        elif not row.get("retracted"):
            outbox.append(_report_row(row, folder="outbox"))
    outbox.reverse()        # the ledger is append-only, so filing order IS time order
    received.reverse()
    return {"inbox": inbox, "outbox": outbox, "read": read, "received": received}
