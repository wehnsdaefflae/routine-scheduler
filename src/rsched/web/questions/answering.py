"""The operator's word on a decision, filed for the asking routine: answer, decline, revise, defer.

All four write through `messages/answerfile`, the one writer of the inbox's answer shape, so a run
consumes them the same way. Filing walks the decision catalog of every home, and a forever-decision
commits under the repo's lock, so it runs on a worker thread; starting a run belongs to the loop,
where the runner lives.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from rsched.config import load_routine
from rsched.core.ids import now_iso
from rsched.messages import answerfile, decline, patchreceipt, questions
from rsched.messages.audit_feedback import Feedback
from rsched.messages.reports import answers
from rsched.readmodels.decisions.catalog import record_dir
from rsched.readmodels.decisions.ledger import audit_decisions
from rsched.runs import registry
from rsched.web.fleet.api_audit import write_feedback

from . import attaching, config_writes, withdrawal
from .records import announce, answered_dir, standing_record

router = APIRouter()


class Answer(BaseModel):
    text: str = ""
    intermediate: bool = False   # dialog reply to a BLOCKING question — it stays open
    # Access requests only: one of `grantoverlay.DECISIONS`.
    decision: str | None = None
    # File the answer AND fire one manual run. Ignored for a conversation (it resumes on its
    # own), an audit decision and a routine whose run is active (it drains the answer itself).
    run_now: bool = False
    # …optionally with the one job that run is for (runs/brief.py)
    brief: str = Field(default="", max_length=300)
    # Set by the `approve & apply` control, which has applied the patch before it posts this:
    # answering never applies one, so only the control can say it happened.
    config_patch_applied: bool = False
    # The files this answer carries, as `attaching` stored and returned them: the answer to a
    # question about a THING is often a photograph of it. Delivered like a message's attachments.
    attachments: list[str] = Field(default_factory=list, max_length=16)

    def accepts(self, match: dict) -> bool:
        """Does this answer ACCEPT the proposal — an option picked, or its patch applied? An
        ask-back or free text is not an acceptance.
        """
        if self.intermediate:
            return False
        return self.config_patch_applied or self.text.strip() in (match.get("options") or [])


class Decline(BaseModel):
    reason: str = Field(default="", max_length=600)   # optional; the phrase stands alone


class Revision(BaseModel):
    text: str


@router.post("/questions/{qid}/answer")
async def answer(request: Request, qid: str, body: Answer) -> dict:
    """File one answer, then resume a finished conversation or fire the "answer & run now"."""
    # A photograph IS an answer: a question about a thing is answered by showing the thing, so a
    # body carrying files but no words is not empty.
    if not body.text.strip() and not body.decision and not body.attachments:
        raise HTTPException(400, "empty answer")
    if qid.startswith("audit:"):
        return await run_in_threadpool(_answer_audit_decision, request, qid, body)
    match, routine_dir, payload = await run_in_threadpool(_file_answer, request, qid, body)
    resumed = await _resume_finished_conversation(request, match, routine_dir)
    fired = await _run_now(request, match, body.brief) if body.run_now else None
    if fired:
        # no await since the fire, so the run's engine cannot have consumed the file yet
        payload["ran_now"] = fired
        answerfile.write(routine_dir, qid, payload)
    return {"ok": True, "routine": match["routine"], "mode": match["mode"],
            # The file is what the RUN reads; the response is what the person who clicked sees,
            # and a silent non-application looks exactly like an applied patch.
            **{k: v for k, v in payload.items() if k.startswith("config_patch")},
            **({"resumed": True} if resumed else {}),
            **({"run_id": fired} if fired else {})}


@router.post("/questions/{qid}/decline")
async def decline_question(request: Request, qid: str, body: Decline) -> dict:
    """Refuse the decision: an ordinary answer carrying the value `decision: "declined"`, so the
    asking routine matches a token instead of parsing prose.
    """
    match, routine_dir, payload = await run_in_threadpool(_file_decline, request, qid, body)
    resumed = await _resume_finished_conversation(request, match, routine_dir)
    return {"ok": True, "routine": match["routine"], "mode": match["mode"],
            "declined": True, "decision": payload["decision"], "text": payload["text"],
            **({"resumed": True} if resumed else {})}


@router.post("/questions/{qid}/revise")
def revise_question_answer(request: Request, qid: str, body: Revision) -> dict:
    """Amend an answer already given. A queued one is rewritten in place; one a run has consumed
    is re-queued from its archive, because a correction no run reads is not a correction.
    """
    if not body.text.strip():
        raise HTTPException(400, "empty revision")
    routine, routine_dir = answered_dir(request.app.state.server, qid)
    try:
        questions.revise_answer(routine_dir, qid, body.text)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    announce(request, qid, routine)
    return {"ok": True, "routine": routine, "revised": True}


@router.post("/questions/{qid}/defer")
def defer_question(request: Request, qid: str) -> dict:
    """Unblock a run parked on a blocking question WITHOUT deciding: the marker releases the
    wait, the engine continues on the stated default, and the record stays open as deferred —
    the timeout path, chosen by the operator.
    """
    server = request.app.state.server
    match = standing_record(server, qid)
    if match["mode"] != "blocking":
        raise HTTPException(400, "only a blocking question can be deferred — a deferred "
                                 "one already waits for a future run")
    routine_dir = record_dir(server, match)
    _refuse_queued(routine_dir, qid)
    answerfile.write(routine_dir, qid, {"defer": True, "source": "web"})
    announce(request, qid, match["routine"])
    return {"ok": True, "deferred": True}


def _answer_audit_decision(request: Request, qid: str, body: Answer) -> dict:
    """A self-audit decision's answer: the tagged feedback message that routine reads."""
    server = request.app.state.server
    match = next((q for q in audit_decisions(server) if q["qid"] == qid), None)
    if match is None:
        raise HTTPException(404, f"no open audit decision {qid!r}")
    text = body.text.strip()
    choice = text if text in match["options"] else ""
    write_feedback(server.routines_home / match["routine"],
                   Feedback(kind="decision", target=qid.removeprefix("audit:"),
                            choice=choice, text="" if choice else text))
    announce(request, qid, match["routine"])
    return {"ok": True, "routine": match["routine"], "mode": "deferred", "meta": True}


def _file_answer(request: Request, qid: str, body: Answer) -> tuple[dict, Path, dict]:
    """Make the config write the answer implies, file it, and tell everyone it concerns.
    Returns (record, the asker's directory, the answer payload).
    """
    server = request.app.state.server
    match = standing_record(server, qid)
    routine_dir = record_dir(server, match)
    payload: dict = {"qid": qid, "text": body.text, "source": "web",
                     "intermediate": body.intermediate and match["mode"] == "blocking",
                     "ts": now_iso()}
    if body.attachments:
        # proven present under the asker's own `attachments/` before the answer promises them
        payload["attachments"] = attaching.accepted(routine_dir, body.attachments)
    if body.decision:
        payload.update(config_writes.decide_access(request, match, routine_dir, body.decision))
    payload.update(config_writes.save_root_check(request, match, routine_dir, body.text))
    payload.update(patchreceipt.receipt(match, applied=body.config_patch_applied))
    answerfile.write(routine_dir, qid, payload)
    # a report-born decision is work another routine owes, and it reads no inbox but its own
    answers.relay(server, match, body.text.strip() or str(body.decision or ""))
    if body.accepts(match):
        withdrawal.withdraw_replaced(request, match, qid)
    announce(request, qid, match["routine"])
    return match, routine_dir, payload


def _file_decline(request: Request, qid: str, body: Decline) -> tuple[dict, Path, dict]:
    """File the refusal and tell everyone it concerns; returns what `_file_answer` does.

    An ACCESS REQUEST is refused: its "no" is a grant decision, the only word that settles a
    blocking request's wait, and a question-scoped one would leave the run parked.
    """
    server = request.app.state.server
    match = standing_record(server, qid)
    if match.get("request"):
        raise HTTPException(400, "this question is an access request — decline it with the "
                                 "typed decision `deny_now` or `deny_forever`, which is what "
                                 "the engine reads to deny the grant")
    routine_dir = record_dir(server, match)
    _refuse_queued(routine_dir, qid)
    payload = decline.payload(qid, body.reason)
    # A "no" to the decision is a "no" to its `config_patch`: unruled, the row would wait in the
    # page's Unapplied band as if nobody had decided on it.
    payload.update(patchreceipt.dismissal(match))
    answerfile.write(routine_dir, qid, payload)
    answers.relay(server, match, payload["text"])
    announce(request, qid, match["routine"])
    return match, routine_dir, payload


def _refuse_queued(routine_dir: Path, qid: str) -> None:
    """409 when an answer already waits: a later click never overwrites the operator's words."""
    if answerfile.path(routine_dir, qid).exists():
        raise HTTPException(409, "an answer for this question is already queued")


async def _resume_finished_conversation(request: Request, match: dict,
                                        routine_dir: Path) -> bool:
    """Resume a FINISHED conversation so the answer is read: it has no next run of its own. A
    routine has one, and a live conversation drains the answer at its next turn.
    """
    if not match.get("conversation"):
        return False
    cfg, _ = load_routine(routine_dir)
    if cfg is None:
        return False
    return bool(await request.app.state.runner.resume_terminal(cfg, reason="converse"))


async def _run_now(request: Request, match: dict, brief: str) -> str | None:
    """Fire one manual run of the asking routine, or None when there is nothing to fire. Reads
    one routine, never the catalog, because this runs on the loop.
    """
    if match.get("conversation") or match.get("background"):
        return None
    state = request.app.state
    info = registry.info(state.server, state.server.routines_home, str(match["routine"]))
    if info is None or state.runner.is_active("routines", info.cfg.slug):
        return None
    return await state.runner.fire(info.cfg, reason="manual", brief=brief)
