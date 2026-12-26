"""The Messages page's STRUCTURED write path: reviewer feedback filed into the self-audit
routine's inbox (`messages/audit_feedback.py`), and the edit of one while it is still queued.

Only tagged feedback lives here, because its text is re-formatted from fields. Free-form text,
and withdrawing ANY queued message, is `routines/messages`'s. A message gone from the inbox was
consumed and is immutable.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request

from rsched.core.ids import now_iso
from rsched.items.records import SELF_AUDIT_SLUG
from rsched.messages import audit_feedback as feedback
from rsched.messages import channels
from rsched.web.routines.queued_messages import rewrite_queued_message

router = APIRouter(tags=["audit"])


def audit_dir(request: Request) -> Path:
    """The self-audit routine's directory on this instance, which may not exist."""
    return request.app.state.server.routines_home / SELF_AUDIT_SLUG


def write_feedback(routine_dir: Path, body: feedback.Feedback) -> str:
    """File feedback for a request and return its message id; one that says nothing is a 400."""
    try:
        return feedback.write_feedback(routine_dir, body)
    except feedback.FeedbackRefusedError as exc:
        raise HTTPException(400, str(exc)) from None


def _delivery(request: Request) -> str:
    """When the routine reads what was just filed."""
    return channels.delivery(feedback.VIA, live=request.app.state.runner.is_active(
        "routines", SELF_AUDIT_SLUG))


@router.post("/audit/feedback")
def audit_feedback(request: Request, body: feedback.Feedback) -> dict:
    """File one piece of feedback; `id` is its handle while it is queued."""
    routine_dir = audit_dir(request)
    if not routine_dir.is_dir():
        raise HTTPException(404, "the self-audit routine is not set up yet")
    msg_id = write_feedback(routine_dir, body)
    return {"ok": True, "id": msg_id, "delivery": _delivery(request)}


@router.put("/audit/feedback/{msg_id}")
def audit_feedback_edit(request: Request, msg_id: str, body: feedback.Feedback) -> dict:
    """Rewrite a queued feedback message in place (same file, so its inbox position holds);
    the original ts is kept and `edited` stamped.
    """
    def edit(prev: dict) -> dict:
        try:
            return feedback.message_payload(body, str(prev.get("ts") or now_iso()),
                                            edited=now_iso())
        except feedback.FeedbackRefusedError as exc:
            raise HTTPException(400, str(exc)) from None

    # `via` confines this editor to its OWN tagged messages: without it a feedback PUT would
    # rewrite any queued inbox file — a routine-page injection, a report delivery.
    rewrite_queued_message(audit_dir(request) / "inbox", msg_id, edit,
                           via=feedback.VIA, noun="feedback")
    return {"ok": True, "id": msg_id, "delivery": _delivery(request)}
