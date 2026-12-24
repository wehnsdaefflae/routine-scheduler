"""The report ledger: every report a run files, and what became of it.

A report is one configuration of a hook — trigger `send`, addressee the target routine or
`triage`. The hook stream (`.control/hooks.jsonl`) is the SOURCE: every fact is written there
first, and `.control/reports.jsonl` is appended as its projection for readers outside the engine
(the operator, routine scripts). Every read folds the stream alone. The ledger is append-only,
so a lifecycle fact is a later EVENT row about the same id; an `R<n>` id is minted only under
the ledger lock; and an addressed report never starts a run — its target's next run drains it.
"""

from __future__ import annotations

import re
from pathlib import Path

from rsched.core import memo
from rsched.core.ids import now_iso
from rsched.core.paths import append_jsonl, file_lock, read_jsonl
from rsched.hooks import store as hookstore
from rsched.hooks.model import Hook, addressee, split_addressee
from rsched.messages import inbox

from . import delivery
from .disposal import Disposal
from .threads import OPEN_THREAD_CAP, ThreadCapError, open_threads, supersedable

REPORTS_FILE = "reports.jsonl"
#: `R` and not `B`: reviewer-backlog items are written `B<n>` in prose and would be mislinked.
REPORT_ID_RE = re.compile(r"^R(\d+)$")

TITLE_MAX = 300

#: The lifecycle events that END a thread. A `delivered` report is still owed an answer and an
#: `answered` one still needs an owner or the work, so neither is a disposition.
TERMINAL_EVENTS = ("retracted", "superseded")


def reports_path(routines_home: Path) -> Path:
    """Where this home's report ledger lives — also what names the instance to `read_reports`."""
    return Path(routines_home) / ".control" / REPORTS_FILE


def next_id(path: Path) -> str:
    """The next free `R<n>`: one past the highest in the ledger file. The counter lives IN the
    data, so there is no sidecar to drift from a restored or hand-edited file.
    """
    highest = 0
    for row in read_jsonl(path):
        if m := REPORT_ID_RE.match(str(row.get("id") or "")):
            highest = max(highest, int(m.group(1)))
    return f"R{highest + 1}"


# ---- a report as a hook, and the ledger row derived from it ---------------------------------

def report_hook(*, report_id: str, routine: str, run_id: str, title: str, detail: str = "",
                target: str = "", disposal: Disposal | None = None,
                supersedes: tuple[str, ...] = (), ts: str = "") -> Hook:
    """The hook a filed report IS. The whole disposal travels in the payload, so the stream can
    reproduce the ledger row; a report's `options` do not — that decision is filed afterwards,
    against the report's id.
    """
    disposal = disposal or Disposal()
    who = addressee("routine", target) if target else addressee("triage")
    payload: dict = {"title": title, "detail": detail}
    if disposal.answers:
        payload["answers"] = disposal.answers
    if disposal.closes:
        payload["closes"] = True
    if disposal.settles:
        payload["settles"] = list(disposal.settles)
    if supersedes:
        payload["supersedes"] = list(supersedes)
    return Hook(id=str(report_id), source="report", trigger={"kind": "send"}, addressee=who,
                payload=payload, delivery="next_prompt", disposition="open",
                origin={"routine": routine, "run_id": run_id}, ts=ts or now_iso())


def event_hook(*, report_id: str, event: str, ts: str = "", run_id: str = "", by: str = "",
               to: str = "") -> Hook:
    """One lifecycle fact about a report, as a hook row carrying the REPORT's id — a later row
    about the same id, never a second item. Its disposition is `settled` only for the events
    that end a thread.
    """
    event = str(event or "")
    payload: dict = {"event": event}
    if run_id:
        payload["run_id"] = run_id
    if by:
        payload["by"] = by
    if to:
        payload["to"] = to
    return Hook(id=str(report_id), source="report", trigger={"kind": "send"},
                addressee=addressee("triage"), payload=payload, delivery="next_prompt",
                disposition="settled" if event in TERMINAL_EVENTS else "open",
                origin={"run_id": run_id} if run_id else {}, ts=ts or now_iso())


def ledger_row(hook: Hook) -> dict:
    """The `reports.jsonl` row for a FILED report, derived from its hook.

    Key order is the ledger's own: the file is read by eye as often as by code. Optional keys
    stay absent rather than empty — `"target": ""` would read as addressed to nobody, which is
    not the same as unaddressed.
    """
    p = dict(hook.payload)
    row: dict = {"id": hook.id, "ts": hook.ts,
                 "routine": str(hook.origin.get("routine") or ""),
                 "run_id": str(hook.origin.get("run_id") or ""),
                 "title": str(p.get("title") or ""), "detail": str(p.get("detail") or "")}
    kind, name = split_addressee(hook.addressee)
    if kind == "routine" and name:
        row["target"] = name
    if answers := str(p.get("answers") or ""):
        row["answers"] = answers
    if p.get("closes"):
        row["closes"] = True
    if supersedes := list(p.get("supersedes") or ()):
        row["supersedes"] = supersedes
    if settles := list(p.get("settles") or ()):
        row["settles"] = settles
    return row


def event_row(hook: Hook) -> dict:
    """The `reports.jsonl` EVENT row derived from a lifecycle hook — `{id, event, ts, …}`."""
    p = dict(hook.payload)
    row: dict = {"id": hook.id, "event": str(p.get("event") or ""), "ts": hook.ts}
    for key in ("run_id", "by", "to"):
        if value := str(p.get(key) or ""):
            row[key] = value
    return row


def rows_for(hook: Hook) -> dict:
    """The ledger row for ANY report hook — a filing or a lifecycle fact."""
    return event_row(hook) if hook.payload.get("event") else ledger_row(hook)


def filed(routines_home: Path, *, report_id: str, routine: str, run_id: str, title: str,
          detail: str = "", target: str = "", disposal: Disposal | None = None,
          supersedes: tuple[str, ...] = (), ts: str = "") -> dict:
    """Write the hook for a FILING and return the ledger row to append. The stream comes first,
    and a failed write raises out of here, so no ledger row exists that the stream lacks.
    """
    hook = report_hook(report_id=report_id, routine=routine, run_id=run_id, title=title,
                       detail=detail, target=target, disposal=disposal, supersedes=supersedes,
                       ts=ts)
    hookstore.write(routines_home, hook)
    return ledger_row(hook)


def event(routines_home: Path, *, report_id: str, event: str, ts: str = "", run_id: str = "",
          by: str = "", to: str = "") -> dict:
    """The same order for a LIFECYCLE fact: its hook is written, its ledger row returned."""
    hook = event_hook(report_id=report_id, event=event, ts=ts, run_id=run_id, by=by, to=to)
    hookstore.write(routines_home, hook)
    return event_row(hook)


# ---- reading --------------------------------------------------------------------------------

def fold_rows(rows: list[dict]) -> list[dict]:
    """One row per report, in filing order, each lifecycle event merged into its report as a
    `delivered: {ts, run_id}` / `retracted: {ts}` / `superseded: {ts, by, to}` key.

    An event is never a filing: one naming no report is dropped rather than becoming a phantom
    item, and one the fold carries no key for (`answered`) changes nothing.
    """
    reports: dict[str, dict] = {}
    for row in rows:
        if not (item_id := str(row.get("id") or "")):
            continue
        kind = row.get("event")
        if not kind:
            reports.setdefault(item_id, dict(row))
        elif item_id not in reports:
            continue
        elif kind == "delivered":
            reports[item_id]["delivered"] = {"ts": row.get("ts", ""),
                                             "run_id": row.get("run_id", "")}
        elif kind == "retracted":
            reports[item_id]["retracted"] = {"ts": row.get("ts", "")}
        elif kind == "superseded" and not reports[item_id].get("superseded"):
            # FIRST fold wins: a row belongs to exactly one thread, and re-stamping it would let
            # a later carrier steal a row an earlier one is already answering for.
            reports[item_id]["superseded"] = {"ts": row.get("ts", ""),
                                              "by": str(row.get("by") or ""),
                                              "to": str(row.get("to") or "")}
    return list(reports.values())


def stream_rows(routines_home: Path) -> list[dict]:
    """Every `reports.jsonl` row the hook stream implies, in stream order."""
    return [rows_for(h) for h in hookstore.read_hooks(routines_home) if h.source == "report"]


def rebuild(routines_home: Path) -> list[dict]:
    """The folded reports, rebuilt from the hook stream alone."""
    return fold_rows(stream_rows(routines_home))


def read_reports(path: Path) -> list[dict]:
    """Every report, folded into one row per id, in filing order — THE read, for every caller.

    `path` names the LEDGER file, which identifies the instance; the stream beside it is what
    is read. Folded once per append, behind a stat fingerprint over the stream, so the returned
    rows are SHARED and must be treated as immutable.
    """
    home = path.parent.parent
    return memo.memoized_shared(f"reports:{path}", [hookstore.hooks_path(home)],
                                lambda: rebuild(home))


# ---- writing --------------------------------------------------------------------------------

def file_report(routines_home: Path, *, routine: str, run_id: str, title: str, detail: str = "",
                target: str = "", target_dir: Path | None = None,
                disposal: Disposal | None = None,
                supersedes: tuple[str, ...] = ()) -> tuple[Path, str, list[str]] | None:
    """Append one report, and deliver it when it is addressed.

    Returns `(path, id, folded)`, or None when the write failed — an I/O error, or the ledger
    lock not taken: two filers past a stalled third would mint the same id, and the fold keeps
    only the first row of an id. `folded` is the subset of `supersedes` actually taken over,
    decided under the lock; each folded row gets a `superseded` event naming this report. The
    row keeps `detail` whole; only the delivered message is clipped.

    Raises `ThreadCapError` when this would open one parallel thread too many to one owner; a
    reply, a settlement and a consolidation (counted by what it really folds) are exempt.
    """
    disposal = disposal or Disposal()
    title = title[:TITLE_MAX]
    path = reports_path(routines_home)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with file_lock(path.with_suffix(".lock")) as held:
            if not held:
                return None
            rows = read_reports(path)
            folded, _ = supersedable(rows, list(supersedes))
            if target and not disposal.answers and not disposal.settles and not folded:
                open_ids = open_threads(rows, routine=routine, target=target)
                if len(open_ids) >= OPEN_THREAD_CAP:
                    raise ThreadCapError(routine, target, open_ids)
            item_id = next_id(path)
            full_detail = str(detail or "")
            append_jsonl(path, filed(
                routines_home, report_id=item_id, routine=routine, run_id=run_id, title=title,
                detail=full_detail, target=target, disposal=disposal,
                supersedes=tuple(folded)))
            for old in folded:
                append_jsonl(path, event(routines_home, report_id=old, event="superseded",
                                         by=item_id, to=target))
        if target and target_dir is not None:
            # The `rep-<id>` stem is an idempotency key: the sender reads its own delivery back
            # by name to see whether it is still queued.
            inbox.file_message(
                target_dir,
                delivery.message_text(item_id, routine, title,
                                      delivery.clip_detail(full_detail, item_id)[0], disposal),
                via="report", name=f"rep-{item_id}",
                extra=delivery.delivery_marks(item_id, routine, disposal))
    except OSError:
        return None
    return path, item_id, folded


def stamp_delivered(routines_home: Path, msgs: list[dict], *, run_id: str) -> list[str]:
    """Record that the target's run drained these messages, and return the report ids it now
    OWES a reply. Anything that is not a delivered report is ignored. Best-effort — a missing
    stamp costs visibility, never the delivery.
    """
    ids = [str(m["report"]) for m in msgs if m.get("report")]
    owed = [str(m["report"]) for m in msgs if m.get("report") and delivery.owes_reply(m)]
    if not ids:
        return []
    ts = now_iso()
    path = reports_path(routines_home)
    try:
        with file_lock(path.with_suffix(".lock")):
            for item_id in ids:
                append_jsonl(path, event(routines_home, report_id=item_id, event="delivered",
                                         ts=ts, run_id=run_id))
    except OSError:
        pass
    return owed


def _undelivered(path: Path, report_id: str, *, unaddressed: str, delivered: str) -> dict:
    """The folded row of an addressed report nobody has drained or retracted. LookupError for an
    unknown id, ValueError — in the caller's words — for a row that is not one.
    """
    row = next((r for r in read_reports(path) if str(r.get("id")) == report_id), None)
    if row is None:
        raise LookupError(f"no report {report_id!r}")
    if not row.get("target"):
        raise ValueError(f"{report_id} is unaddressed — {unaddressed}")
    if row.get("retracted"):
        raise ValueError(f"{report_id} is already retracted")
    if row.get("delivered"):
        raise ValueError(f"{report_id} {delivered}")
    return row


def retract_report(routines_home: Path, report_id: str) -> dict:
    """Withdraw an addressed report whose delivery STILL WAITS in the target's inbox: unlink the
    message and append a `retracted` event. Returns the folded row as it was before.

    The report row itself is never rewritten — it is the run's utterance. Raises LookupError
    for an unknown id and ValueError for a row that cannot be retracted.
    """
    path = reports_path(routines_home)
    with file_lock(path.with_suffix(".lock")):
        picked_up = "was already picked up by the target — a consumed message cannot be retracted"
        row = _undelivered(path, report_id, delivered=picked_up,
                           unaddressed="there is no pending delivery to retract")
        inbox_dir = Path(routines_home) / str(row["target"]) / "inbox"
        try:
            (inbox_dir / f"msg-rep-{report_id}.json").unlink()
        except FileNotFoundError:
            # No delivered stamp, yet the file is gone: with the inbox still there a drain got
            # to it first (the stamp lags the rename). A target whose inbox no longer exists
            # can never consume it, so the retraction stands.
            if inbox_dir.is_dir():
                raise ValueError(f"{report_id} {picked_up}") from None
        append_jsonl(path, event(routines_home, report_id=report_id, event="retracted"))
    return row


def discard_undelivered_report(routines_home: Path, report_id: str) -> dict:
    """Discard an addressed report whose delivery is ABSENT — a row with a target and no inbox
    message, which no run can ever drain. Appends a `retracted` event, so the row reads dropped.

    The mirror of `retract_report`: it refuses while a delivery still waits (that one is
    retract's to withdraw). Returns the folded row before the discard; raises as retract does.
    """
    path = reports_path(routines_home)
    with file_lock(path.with_suffix(".lock")):
        row = _undelivered(path, report_id, unaddressed="there is no delivery to discard",
                           delivered="was delivered — it is not an undelivered orphan")
        inbox_dir = Path(routines_home) / str(row["target"]) / "inbox"
        if (inbox_dir / f"msg-rep-{report_id}.json").exists():
            raise ValueError(f"{report_id} has a delivery still waiting in {row['target']}'s "
                             "inbox — retract it instead of discarding")
        append_jsonl(path, event(routines_home, report_id=report_id, event="retracted"))
    return row
