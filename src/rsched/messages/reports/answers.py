"""The operator's ANSWER to a question a report raised: recorded on the report ledger as an
`answered` event, and relayed to the routine that owns the work.

A decided report is not a disposed-of one — unrouted work still needs an owner, routed work
still needs building — so `answered` is not a terminal event: the row stays open and now says
what was decided. The event is written for every answered report, routed or not, because an
unrouted one has no other reader. Every write here is best-effort: the answer is already
durable in the question's own record, and a ledger that cannot be appended never fails a click.
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from rsched.core.paths import append_jsonl, file_lock, read_jsonl
from rsched.messages import inbox

from . import ledger

#: What the answer's text is cut to in the ledger row: a handle a triager reads, not a
#: transcript — the whole answer lives in the question's record.
ANSWER_MAX = 400


class Instance(Protocol):
    """Whatever knows where the instance's routines live — a `ServerConfig` in practice."""

    @property
    def routines_home(self) -> Path: ...


def _handle(answer: object) -> str:
    """The answer as one ledger-sized line."""
    return " ".join(str(answer or "").split())[:ANSWER_MAX]


def _latest(path: Path, report_id: str) -> str:
    """The ledger's latest `answered` word on this report, or ""."""
    latest = ""
    for row in read_jsonl(path):
        if row.get("event") == "answered" and str(row.get("id") or "") == report_id:
            latest = str(row.get("by") or "")
    return latest


def _append(routines_home: Path, report_id: str, text: str, routine: str) -> bool | None:
    """Append the `answered` event: True when a row was written, False when `text` repeats the
    ledger's latest word on this report, None when there was nothing to write or the ledger
    could not be read or appended.

    Only the LATEST answer is compared, under the append's own lock: the same question can be
    posted twice and one answer is one fact, while a correction — or a return to an earlier
    wording after one in between — is a new fact.
    """
    if not report_id or not text:
        return None
    path = ledger.reports_path(routines_home)
    try:
        with file_lock(path.with_suffix(".lock")):
            if _latest(path, report_id) == text:
                return False
            append_jsonl(path, ledger.event(routines_home, report_id=report_id,
                                            event="answered", by=text, to=routine))
    except OSError:
        return None
    return True


def record(routines_home: Path, report_id: str, answer: str, *, routine: str = "") -> bool:
    """Append the `answered` event for `report_id`. True when a row was written."""
    return _append(routines_home, report_id, _handle(answer), routine) is True


def relay(server: Instance, match: dict, text: str) -> None:
    """Record the answer to a report-born decision on the ledger, and tell the routine that
    OWNS the work what was decided.

    The target gets an ordinary inbox message its next scheduled run drains, keyed on the
    report id. An identical repeat tells it nothing new — the key only holds while the message
    is queued — but an answer the ledger could not be asked about still goes out: telling the
    target twice is a cost, losing the decision is not survivable.
    """
    report_id = str(match.get("report") or "")
    if not report_id:
        return
    target = str(match.get("report_target") or "")
    written = _append(server.routines_home, report_id, _handle(text), target)
    if not target or written is False:
        return
    target_dir = server.routines_home / target
    if not (target_dir / "routine.yaml").is_file():
        return
    inbox.file_message(target_dir,
                       f"[decision on {report_id}] The user answered the question that report "
                       f"raised, from {match.get('routine')}: {text}",
                       via="web", name=f"decision-{report_id}")
