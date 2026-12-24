"""REVIEWER FEEDBACK to the self-audit routine: a comment on a finding or the answer to one of
its decisions, filed as a tagged message in its inbox — and what its inbox says back.

Feedback rides the ordinary message channel, so the routine consumes it like any user message.
The record keeps the structured fields beside the formatted text, so a still-queued one can be
re-opened and re-formatted. An answered decision also writes a durable marker, because the
message alone is gone the moment a run drains it. The same feedback twice is one file.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from pydantic import BaseModel

from rsched.core import stamps
from rsched.core.ids import now_iso
from rsched.core.paths import atomic_write_json, file_lock, read_json

from . import inbox

#: The `via` of a feedback message — what confines the feedback editor to its own messages.
VIA = "web-audit"

#: The text of an answered decision as `_format` writes it: group 1 the decision id, group 2
#: what was chosen. DOTALL because a free-text answer spans lines.
_ANSWER_TEXT_RE = re.compile(r"\[AUDIT decision · ([^\]]+)\] selected: (.*)", re.DOTALL)


class FeedbackRefusedError(ValueError):
    """Feedback that names no target, says nothing, or is of no known kind."""


class Feedback(BaseModel):
    """One piece of reviewer feedback, as the page posts it."""

    kind: str                       # "comment" | "decision" | "general"
    target: str | None = None       # finding/decision id (F1, D1, …) for comment/decision
    text: str | None = None         # the comment / free note / optional decision note
    choice: str | None = None       # the chosen option, for a decision


def _format(fb: Feedback) -> str:
    """The tagged text a run reads. Raises `FeedbackRefusedError` for feedback it cannot say."""
    text = (fb.text or "").strip()
    target = (fb.target or "").strip()
    if fb.kind == "comment":
        if not target or not text:
            raise FeedbackRefusedError("a comment needs a target finding and text")
        return f"[AUDIT feedback · finding {target}] {text}"
    if fb.kind == "decision":
        choice = (fb.choice or "").strip()
        if not target or not (choice or text):
            raise FeedbackRefusedError("a decision needs a target and a choice or note")
        base = f"[AUDIT decision · {target}] selected: {choice or '(free text)'}"
        return f"{base} — {text}" if text else base
    if fb.kind == "general":
        if not text:
            raise FeedbackRefusedError("empty note")
        return f"[AUDIT note] {text}"
    raise FeedbackRefusedError(f"unknown feedback kind {fb.kind!r}")


def message_payload(body: Feedback, ts: str, edited: str | None = None) -> dict:
    """One feedback message record: `text` is what the engine injects; the structured fields
    exist only so a queued message can be re-opened and re-formatted.
    """
    payload = {"text": _format(body), "ts": ts, "via": VIA,
               "kind": body.kind, "target": (body.target or "").strip(),
               "choice": (body.choice or "").strip(), "raw": (body.text or "").strip()}
    if edited:
        payload["edited"] = edited
    return payload


def _record_decision_answer(routine_dir: Path, decision_id: str) -> None:
    """Mark this decision answered, durably. A mid-run delivery consumes the message at once,
    and a decision the report still lists open would then be presented, and answered, again.
    Under the file's lock: answers arrive on worker threads, and two unlocked
    read-modify-writes keep one marker.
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
    """The inbox stem for ONE piece of feedback, keyed on its CONTENT: a repeated click
    replaces the queued file, while a different answer to the same decision files its own.
    """
    key = "\u0000".join(str(fields.get(k) or "") for k in ("kind", "target", "choice", "raw"))
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]
    return f"audit-{fields.get('kind') or 'feedback'}-{digest}"


def write_feedback(routine_dir: Path, body: Feedback) -> str:
    """File one feedback message in the self-audit inbox and return its message id — the handle
    for editing or withdrawing it until a run consumes it. A decision is also marked answered.
    Raises `FeedbackRefusedError`, writing nothing, for feedback that says nothing.
    """
    fields = message_payload(body, "")
    path = inbox.file_message(routine_dir, fields["text"], via=VIA,
                              name=_idempotency_stem(fields),
                              extra={k: v for k, v in fields.items()
                                     if k not in ("text", "ts", "via")})
    if body.kind == "decision" and (body.target or "").strip():
        _record_decision_answer(routine_dir, (body.target or "").strip())
    return path.stem


def queued_messages(routine_dir: Path) -> list[dict]:
    """EVERY message still queued in the inbox, by `id` — what the next run will pick up, and
    what can still be edited or withdrawn. Tagged feedback carries its structured fields so
    the page re-opens the right editor; any other message is listed by its text alone.
    """
    return [{"id": path.stem, "text": str(obj.get("text") or ""), "ts": str(obj.get("ts") or ""),
             "kind": str(obj.get("kind") or ""), "target": str(obj.get("target") or ""),
             "choice": str(obj.get("choice") or ""), "raw": str(obj.get("raw") or ""),
             "from": str(obj.get("from") or obj.get("source") or obj.get("via") or "user"),
             **inbox.optional_freight(obj)}
            for path, obj in inbox.queued(routine_dir) if obj is not None]


def queued_answer_words(routine_dir: Path) -> dict[str, str]:
    """`{decision id: what the user chose}` for every decision answer still queued. Best-effort
    by construction: once a run drains the message only the durable marker is left, and a
    caller falls back to it rather than inventing words nobody wrote.
    """
    out: dict[str, str] = {}
    for _path, obj in inbox.queued(routine_dir):
        if obj is not None and (m := _ANSWER_TEXT_RE.match(str(obj.get("text") or ""))):
            out[m.group(1).strip().upper()] = m.group(2).strip()
    return out


def answered_decisions(routine_dir: Path, report: object) -> list[str]:
    """The decision ids the user DURABLY answered at-or-after this report's `generated` — the
    one rule every surface uses to keep an answered decision from reading as open, whether or
    not a run has consumed its message. Compared as INSTANTS: two offset stamps compared as
    text reverse across a DST change.
    """
    if not isinstance(report, dict):
        return []
    answered = read_json(routine_dir / "audit" / "decisions-answered.json")
    if not isinstance(answered, dict):
        return []
    generated = str(report.get("generated") or "")
    return [str(did) for did, marker in answered.items()
            if str(marker or "") and stamps.at_or_after(marker, generated)]
