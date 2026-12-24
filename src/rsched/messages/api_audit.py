"""The reviewer-feedback channel: comments on findings and decision answers written into
the self-audit routine's inbox as tagged messages. The Messages page (`api_items`) is the
READ half — every finding, decision and report with its status; this module is the page's
STRUCTURED write path. Free-form text (the note for the next run) is a plain user message
since D74 and goes through `api_messages` like on any routine page, which also owns
withdrawing ANY queued message — only the tagged-feedback create/edit live here, because
only they re-format text from structured fields.

Feedback reuses the standard inbox message channel (`msg-*.json`, drained as a user message),
so the routine consumes it on its next/current run with no engine changes. Until a run drains
it, a queued message stays editable (PUT by its id) — the message file keeps the structured
fields (kind/target/choice/raw) alongside the formatted text so an edit can re-format cleanly.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from rsched.core import stamps
from rsched.core.ids import now_iso
from rsched.core.paths import atomic_write_json, file_lock, read_json
from rsched.items.item_records import SELF_AUDIT_SLUG
from rsched.web.routines.routines_common import rewrite_queued_message

from . import inbox
from .inbox import optional_freight

router = APIRouter(tags=["audit"])


def _routine_dir(request: Request) -> Path:
    return request.app.state.server.routines_home / SELF_AUDIT_SLUG


def queued_messages(routine_dir: Path) -> list[dict]:
    """EVERY message still sitting in the inbox (not yet consumed by a run) — the Messages
    page shows these so a reviewer sees exactly what the next self-audit run will pick up,
    and can edit or withdraw any of it (by `id`) until then. Tagged reviewer feedback
    carries its structured fields (`kind`/…) so the page re-opens the right editor; a plain
    user message, an engine-filed one, or a delivered report is listed by its text alone.
    """
    inbox = routine_dir / "inbox"
    if not inbox.is_dir():
        return []
    out = []
    for path in sorted(inbox.glob("msg-*.json")):
        obj = read_json(path)
        if not isinstance(obj, dict):
            continue
        item = {"id": path.stem, "text": str(obj.get("text") or ""), "ts": str(obj.get("ts") or ""),
                "kind": str(obj.get("kind") or ""), "target": str(obj.get("target") or ""),
                "choice": str(obj.get("choice") or ""), "raw": str(obj.get("raw") or ""),
                "from": str(obj.get("from") or obj.get("source") or obj.get("via") or "user"),
                # D275: the files the operator attached, so the GLOBAL Messages page shows
                # them back the way the routine's own panel does — in the one spelling the
                # `msg-*` shape's owner defines (`engine/inbox.optional_freight`), which is
                # also where the list guard lives. This copy had none, so a malformed
                # `attachments` value rendered on the routine's page and raised here.
                # by NAME, not `inbox.optional_freight`: the local `inbox` below is the
                # directory Path and shadows the module for the rest of this function.
                **optional_freight(obj)}
        out.append(item)
    return out


def answered_decisions(routine_dir: Path, report: object) -> list[str]:
    """Decision ids the user DURABLY answered at-or-after this report's `generated` — the
    exact rule the Decisions page (`_audit_decisions`) uses to keep an answered decision
    hidden. The Messages page reads this so an answered decision reads as answered HERE too,
    even after a run has consumed its inbox feedback message. Without it the page
    reconstructs answered-state from the queued messages alone, so a decision re-presents
    as open the moment a run drains its message — the "not synced everywhere" bug.
    """
    if not isinstance(report, dict):
        return []
    answered = read_json(routine_dir / "audit" / "decisions-answered.json")
    if not isinstance(answered, dict):
        return []
    generated = str(report.get("generated") or "")
    # as INSTANTS (F771): a text compare of two offset stamps reverses across a DST change,
    # and this is the same gate the Decisions page uses — both read answered-ness wrong on
    # 2026-10-25, so six answered decisions were presented to the operator again.
    return [str(did) for did, marker in answered.items()
            if str(marker or "") and stamps.at_or_after(marker, generated)]


class Feedback(BaseModel):
    kind: str                       # "comment" | "decision" | "general"
    target: str | None = None       # finding/decision id (F1, D1, …) for comment/decision
    text: str | None = None         # the comment / free note / optional decision note
    choice: str | None = None       # the chosen option, for a decision


def _format_feedback(fb: Feedback) -> str:
    text = (fb.text or "").strip()
    target = (fb.target or "").strip()
    if fb.kind == "comment":
        if not target or not text:
            raise HTTPException(400, "a comment needs a target finding and text")
        return f"[AUDIT feedback · finding {target}] {text}"
    if fb.kind == "decision":
        choice = (fb.choice or "").strip()
        if not target or not (choice or text):
            raise HTTPException(400, "a decision needs a target and a choice or note")
        base = f"[AUDIT decision · {target}] selected: {choice or '(free text)'}"
        return f"{base} — {text}" if text else base
    if fb.kind == "general":
        if not text:
            raise HTTPException(400, "empty note")
        return f"[AUDIT note] {text}"
    raise HTTPException(400, f"unknown feedback kind {fb.kind!r}")


def _message_payload(body: Feedback, ts: str, edited: str | None = None) -> dict:
    """One inbox message: `text` is what the engine injects; the structured fields exist
    only so the web layer can re-open and re-format it while it is still queued.
    """
    payload = {"text": _format_feedback(body), "ts": ts, "via": "web-audit",
               "kind": body.kind, "target": (body.target or "").strip(),
               "choice": (body.choice or "").strip(), "raw": (body.text or "").strip()}
    if edited:
        payload["edited"] = edited
    return payload


def _record_decision_answer(routine_dir, decision_id: str) -> None:
    """Durable marker that the user answered this decision. The inbox message alone is
    not enough: a mid-run delivery consumes it instantly, and with the report still
    listing the decision open it re-enters the Decisions inbox — the user answers again,
    the routine gets the same injection again, forever. The marker outlives consumption;
    _audit_decisions hides a decision answered at-or-after the report's `generated`
    until a NEWER report explicitly lists it open again.

    Under the file's lock: answers arrive on worker threads (this route and the Decisions
    page's), and two read-modify-writes at once kept one marker — the other decision then
    re-presented as open, the loop this marker exists to end.
    """
    path = routine_dir / "audit" / "decisions-answered.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    with file_lock(path.with_suffix(".lock")):
        data = read_json(path)
        if not isinstance(data, dict):
            data = {}
        data[decision_id] = now_iso()
        atomic_write_json(path, data)


def _idempotency_stem(fields: dict) -> str:
    """The inbox stem for ONE piece of feedback — the same feedback twice is the same file.

    F772: answering one audit decision wrote TWO byte-identical inbox messages a second
    apart, and nothing in this path was idempotent, so the routine read the same answer
    twice. The cause is upstream and in the console (`static/views/questions.js:436`
    defers a repaint only while an INPUT/TEXTAREA/SELECT holds focus, so a click on a
    BUTTON does not: answering publishes a bus event, the list repaints mid-POST, the
    locked form is replaced by a fresh enabled one, the card still reads unanswered, and
    the person clicks the same option again — measured over `.ui-traces/`, 60 doubled
    click pairs across two days, NONE of them under 400 ms, so not one was a double-fire).

    The deterministic stem is the floor under all of that, and it is the mechanism this
    writer already offers for exactly this purpose (`inbox.file_message`'s `name`: a
    report delivery is `msg-rep-<id>` so a re-delivery REPLACES the queued one). Keyed on
    the CONTENT, so a duplicate collapses while a genuinely different answer to the same
    decision still files as its own message — and a changed answer filed after the first
    was consumed is a revision, which it has always been.
    """
    import hashlib

    key = "\u0000".join(str(fields.get(k) or "") for k in ("kind", "target", "choice", "raw"))
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]
    return f"audit-{fields.get('kind') or 'feedback'}-{digest}"


def write_feedback(routine_dir, body: Feedback) -> str:
    """Format + drop one feedback message into the self-audit inbox (shared with the
    Decisions page, which answers audit decisions through the same channel). Returns the
    message id — the handle for editing/withdrawing it until a run consumes it.
    Filed through `engine.inbox.file_message`, the ONE writer of the msg-* shape — the
    filename this used to build was a character-for-character copy of that function's, which
    is the shape of drift the single writer exists to prevent. The structured fields ride in
    `extra`; the in-place EDITOR below still rewrites the same file through
    `_message_payload`, because replacing a queued message must keep its name and its
    position in the inbox.
    """
    fields = _message_payload(body, "")
    path = inbox.file_message(routine_dir, fields["text"], via="web-audit",
                              name=_idempotency_stem(fields),
                              extra={k: v for k, v in fields.items()
                                     if k not in ("text", "ts", "via")})
    if body.kind == "decision" and (body.target or "").strip():
        _record_decision_answer(routine_dir, (body.target or "").strip())
    return path.stem


@router.post("/audit/feedback")
def audit_feedback(request: Request, body: Feedback) -> dict:
    routine_dir = _routine_dir(request)
    if not routine_dir.is_dir():
        raise HTTPException(404, "the self-audit routine is not set up yet")
    msg_id = write_feedback(routine_dir, body)
    active = request.app.state.runner.is_active("routines", SELF_AUDIT_SLUG)
    return {"ok": True, "id": msg_id, "delivery": "mid-run" if active else "next-run"}


@router.put("/audit/feedback/{msg_id}")
def audit_feedback_edit(request: Request, msg_id: str, body: Feedback) -> dict:
    """Rewrite a queued message in place (same file, so its inbox position holds); the
    original ts is kept and `edited` stamped. Gone from the inbox = consumed = immutable.
    """
    # via="web-audit" is what confines this editor to its OWN tagged messages: the shared
    # resolver defaults to no filter, and without it a feedback PUT would rewrite any queued
    # inbox file — a question answer, a routine-page injection, a report delivery.
    rewrite_queued_message(_routine_dir(request) / "inbox", msg_id,
                           lambda prev: _message_payload(body, str(prev.get("ts") or now_iso()),
                                                         edited=now_iso()),
                           via="web-audit", noun="feedback")
    active = request.app.state.runner.is_active("routines", SELF_AUDIT_SLUG)
    return {"ok": True, "id": msg_id, "delivery": "mid-run" if active else "next-run"}


