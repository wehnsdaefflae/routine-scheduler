"""Taking a card off the page without an answer: retract, supersede, and the cards an accepted
replacement names.

A withdrawal is not an answer: nobody spoke, so no answer file is written and nothing reaches a
run. The record moves into the archive with its stamp (`messages/withdraw`), which is where the
page reads why the card is gone. The routes are the OPERATOR's — a run withdraws its own cards
through `ask_user`'s `supersedes` (`engine/asks/supersede.py`), and another routine's card is only
NAMED there, because no routine removes another's question on its own judgment.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from rsched.messages import answerfile, questions, withdraw
from rsched.readmodels.decisions.catalog import find_question, record_dir

from .records import announce, standing_record

router = APIRouter()

#: Row keys the read model adds. The archive is the question as it was ASKED, so a run state or
#: a pickup that was true only while the card was open stays out of it.
_SERVED_KEYS = frozenset({"run_id", "run_state", "pickup", "answered", "answer", "answer_source",
                          "snoozed", "routine", "conversation", "background", "owner"})


class Withdrawal(BaseModel):
    reason: str = Field(default="", max_length=600)   # shown in place of the card


class Supersession(Withdrawal):
    by: str = Field(min_length=1, max_length=120)     # the qid that is the live card now


@router.post("/questions/{qid}/retract")
def retract_question(request: Request, qid: str, body: Withdrawal) -> dict:
    """Withdraw the question: its premise is gone and nothing replaces it."""
    match, routine_dir = _withdrawable(request, qid)
    return _withdraw(request, match, routine_dir, withdraw.RETRACTED,
                     withdraw.stamp(body.reason))


@router.post("/questions/{qid}/supersede")
def supersede_question(request: Request, qid: str, body: Supersession) -> dict:
    """Hand this matter to the question `by` names. A retraction may leave the matter with no
    card, a supersession must not — so the carrier has to be an OPEN record.
    """
    match, routine_dir = _withdrawable(request, qid)
    carrier = body.by.strip()
    if carrier == qid:
        raise HTTPException(400, "a question cannot supersede itself — retract it instead if "
                                 "its premise is gone")
    live = find_question(request.app.state.server, carrier)
    if live is None or live.get("settled"):
        raise HTTPException(400, f"no open question {carrier!r} to take this matter over — "
                                 f"file the new question first, then supersede this one with "
                                 f"its qid, or retract this one if nothing replaces it")
    return _withdraw(request, match, routine_dir, withdraw.SUPERSEDED_BY,
                     withdraw.stamp(body.reason, by=carrier))


def withdraw_replaced(request: Request, match: dict, qid: str) -> None:
    """Withdraw every open card the accepted replacement `match` names in `supersedes`. A named
    card answered, withdrawn or parked on a live run since the filing is left as it is.
    """
    server = request.app.state.server
    for target in (str(t) for t in match.get("supersedes") or []):
        found = find_question(server, target)
        if found is None or found.get("settled") or found.get("mode") == "blocking":
            continue
        routine_dir = record_dir(server, found)
        if answerfile.path(routine_dir, target).exists():
            continue
        event = withdraw.stamp(f"replaced by {match.get('routine')}'s {qid}, which the "
                               "operator accepted", by=qid)
        try:
            _archive(routine_dir, found, withdraw.SUPERSEDED_BY, event)
        except ValueError:      # its archive row holds a real answer: settled, not withdrawable
            continue
        announce(request, target, str(found["routine"]))


def _withdrawable(request: Request, qid: str) -> tuple[dict, Path]:
    """(record, the asker's directory) for a card that may still be withdrawn, or the refusal
    naming the verb that applies instead.
    """
    server = request.app.state.server
    match = standing_record(server, qid)
    if match["mode"] == "blocking":
        raise HTTPException(400, "this question parks a live run, which is waiting on it — "
                                 "withdrawing it would leave that run waiting for a card "
                                 "that no longer exists; defer it to release the run onto "
                                 "its stated default")
    routine_dir = record_dir(server, match)
    if answerfile.path(routine_dir, qid).exists():
        raise HTTPException(409, "an answer for this question is already queued — the "
                                 "operator has decided it and no run has read him yet; read "
                                 "the answer instead of withdrawing the question")
    return match, routine_dir


def _withdraw(request: Request, match: dict, routine_dir: Path, key: str, event: dict) -> dict:
    """Move the record under `key` with its stamp, announce it, and return the route's reply."""
    try:
        _archive(routine_dir, match, key, event)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    announce(request, str(match["qid"]), match["routine"])
    return {"ok": True, "routine": match["routine"], "mode": match["mode"],
            "withdrawn": True, key: event}


def _archive(routine_dir: Path, match: dict, key: str, event: dict) -> None:
    """Archive the record, then take it off the page — in that order, so a failure leaves the
    card standing rather than losing it. ValueError when the archive already holds an answer.
    """
    qid = str(match["qid"])
    question = {k: v for k, v in match.items() if k not in _SERVED_KEYS}
    questions.archive_withdrawn(routine_dir, qid, question, event, key=key)
    questions.drop_pending(routine_dir, qid)
