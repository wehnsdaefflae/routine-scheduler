"""The ASK protocol: turning a run's need for a human into a decision record, and back.

Every kind of required user feedback — plain asks, approvals, access requests — files the same
record (`questions.file_question`). A blocking one waits up to the routine's `ask_timeout_min`,
the wait credited back to the wall-clock budget; on timeout the run CONTINUES on its stated
`default`. Whatever ends the wait without settling it, an abort included, leaves the record open
as deferred, so a late answer still reaches the next run. An ASK BACK decides nothing: it ends
the wait at once with the operator's words (`dialog.py`), and nothing is granted or run on it.
"""

from __future__ import annotations

import time
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from rsched.core.ids import question_id
from rsched.engine.loop import machinelease
from rsched.engine.loop.control import RunAborted
from rsched.messages import inbox, questions
from rsched.permissions import availability
from rsched.permissions.entities import parse_entity
from rsched.runs import isolation, runkind
from rsched.settings import config_bridge

from . import dialog, exposure, grantoverlay, patchqueue, supersede
from .grammar import proof_note
from .replies import held_not_settled


@dataclass(frozen=True)
class _Decision:
    """One decision as it is asked: everything its record says, checked before it is filed."""

    qid: str
    mode: str
    question: str
    options: list[str]
    qtype: str
    #: What it is ABOUT (the util or rule an approval names, a request's entity ids, "" for a
    #: plain question). `(qtype, subject)` keys a record an ask-back left open.
    subject: str
    default: str
    request: list[str]
    patch: dict | None
    patch_target: str
    batch: str
    blocks_work: bool
    proof: dict | None
    replaces: list[str]

    def seen(self, **fields: object) -> dict:
        """The observation of the asking action."""
        return {"kind": "ask_user", "qid": self.qid, "mode": self.mode, **fields}

    @property
    def request_field(self) -> dict:
        return {"request": self.request} if self.request else {}

    @property
    def default_field(self) -> dict:
        return {"default": self.default} if self.default else {}

    @property
    def proof_field(self) -> dict:
        note = proof_note(self.proof)
        return {"proof_note": note} if note else {}


def _free_qid(ctx) -> str:
    """A decision-record id no OPEN record already uses.

    One turn can file two records and `file_question` overwrites unconditionally, so a suffix is
    added. Read from the ROOT routine's dir: a child shares its parent's run_ts, so the two
    asking on the same turn derive the same base id.
    """
    base = question_id(ctx.run_ts, ctx.turn)
    pending = ctx.root_routine_dir / "questions" / "pending"
    qid, n = base, 1
    while (pending / f"{qid}.json").exists():
        n += 1
        qid = f"{base}-{n}"
    return qid


def _unescaped(text: str) -> str:
    r"""Literal backslash-n sequences, which some models double-escape, as real newlines."""
    return text.replace("\\r\\n", "\n").replace("\\n", "\n")


def file_report_decision(loop, *, question: str, options: list[str],
                         report_id: str, target: str = "") -> str:
    """File the decision record of a REPORT that carries options, and return its qid.

    Naming options says the report's question is the OPERATOR's, so it goes where every operator
    surface looks. Always deferred: the run is not parked on it.
    """
    ctx = loop.ctx
    qid = _free_qid(ctx)
    picks = list(options)
    ctx.transcript.event("question", {"qid": qid, "mode": "deferred", "question": question,
                                      "options": picks, "type": "report",
                                      "subject": report_id})
    questions.file_question(ctx.root_routine_dir, qid, question, picks, ctx.run_ts,
                            qtype="report", report=report_id, report_target=target)
    ctx.asks_deferred += 1
    return qid


def handle_ask(loop, action: dict, poll_s: float, qtype: str = "question",
               subject: str = "", batch: str = "") -> dict:
    """File one decision record and, for a blocking ask, wait for its answer.

    `batch` is the id the records of ONE `ask_user` action share (`batch.handle`).
    """
    ctx = loop.ctx
    decision = _compose(ctx, action, qtype=qtype, subject=subject, batch=batch)
    if isinstance(decision, str):
        return {"kind": "ask_user", "error": decision}
    # `subject` rides the event so a resumed leg can re-key an open dialog
    ctx.transcript.event("question", {
        "qid": decision.qid, "mode": decision.mode, "question": decision.question,
        "options": decision.options, "type": decision.qtype, **decision.default_field,
        **({"subject": decision.subject} if decision.subject else {}),
        **decision.request_field})
    if decision.mode == "deferred":
        return _defer(loop, decision)
    return _wait(loop, decision, poll_s)


def _compose(ctx, action: dict, *, qtype: str, subject: str, batch: str) -> _Decision | str:
    """The decision this action asks for, or why it cannot be filed. Files nothing."""
    options = list(action.get("options") or [])
    patch = action.get("config_patch") if isinstance(action.get("config_patch"), dict) else None
    # checked where the record is written, so a patch the apply would refuse, or one whose
    # rendered choices and payload could disagree, never reaches the Decisions page
    patch_target, patch_error = config_bridge.resolve(ctx, patch, options)
    replaces, replace_error = supersede.resolve(ctx, action.get("supersedes"))
    if error := patch_error or replace_error:
        return error
    request, question = exposure.widen(ctx, availability.request_ids(action),
                                       str(action["question"]))
    if request:
        qtype, subject = "request", " ".join(sorted(request))
        folders = [name for cls, name in filter(None, map(parse_entity, request))
                   if cls == "fs-write"]
        if warning := isolation.grant_warning(ctx.server, ctx.routine, folders):
            question = f"{question.rstrip()}\n\n[{warning}.]"
    default = str(action.get("default") or "").strip()
    if qtype == "question":
        # plain prose only: an approval embeds util SOURCE, where the sequence is intended
        question, default = _unescaped(question), _unescaped(default)
    if ctx.depth > 0:
        # a child has no page of its own, so the record names who is asking
        question = f"[child run #{ctx.sub_n} {ctx.sub_label!r}] {question}"
    cannot_wait = ctx.depth > 0 or runkind.is_detached_run(ctx)
    return _Decision(
        qid=_free_qid(ctx), question=question, options=options, qtype=qtype, subject=subject,
        mode="deferred" if cannot_wait else action.get("mode") or "deferred",
        default=default, request=request, patch=patch, patch_target=patch_target, batch=batch,
        blocks_work=bool(action.get("blocks_work")),
        proof=action.get("proof") if isinstance(action.get("proof"), dict) else None,
        replaces=replaces)


def _file(ctx, d: _Decision, *, mode: str = "deferred", expires: str = "") -> None:
    """Write the record to the ROOT routine's dir, where a person reads it: a child's own is a
    workspace no surface scans.
    """
    questions.file_question(
        ctx.root_routine_dir, d.qid, d.question, d.options, ctx.run_ts, mode=mode, qtype=d.qtype,
        default=d.default, expires=expires, config_patch=d.patch, config_target=d.patch_target,
        request=d.request, batch=d.batch, blocks_work=d.blocks_work, proof=d.proof,
        supersedes=d.replaces)


def _leave_open(ctx, d: _Decision) -> None:
    """(Re)file the record as deferred: the run goes on without the decision."""
    _file(ctx, d)
    ctx.asks_deferred += 1


def _defer(loop, d: _Decision) -> dict:
    """File a decision the run does not wait for."""
    ctx = loop.ctx
    queued, not_applied = patchqueue.take(
        ctx, d.patch, qid=d.qid, question=d.question, config_target=d.patch_target,
        needs_answer=bool(d.options or d.request))
    if queued:
        return d.seen(**queued)
    _leave_open(ctx, d)
    dialog.supersede(loop, ctx.root_routine_dir, (d.qtype, d.subject))
    replaced = supersede.fold_own(ctx, d.qid, d.replaces) if d.replaces else ""
    return d.seen(**d.proof_field,
                  **({"supersede_note": replaced} if replaced else {}),
                  **d.request_field,
                  **({"config_not_applied": not_applied} if not_applied else {}))


def _wait(loop, d: _Decision, poll_s: float) -> dict:
    """File a decision the run parks on, and wait for the reply that ends the wait. The record
    is durable from the start, so no surface depends on a live status file to show it.
    """
    ctx = loop.ctx
    timeout_min = ctx.budgets.ask_timeout_min
    expires = ((datetime.now().astimezone() + timedelta(minutes=timeout_min))
               .isoformat(timespec="seconds"))
    _file(ctx, d, mode="blocking", expires=expires)
    dialog.supersede(loop, ctx.root_routine_dir, (d.qtype, d.subject))
    if d.replaces:   # the observation of a blocking ask is its answer; the note is not carried
        supersede.fold_own(ctx, d.qid, d.replaces)
    ctx.write_status("waiting_user",
                     question={"qid": d.qid, "question": d.question, "options": d.options,
                               "asked": ctx.run_ts, "expires": expires, "type": d.qtype,
                               **d.default_field,
                               **config_bridge.live_fields(ctx, d.patch, d.patch_target),
                               **d.request_field})
    started = time.monotonic()
    try:
        # a child's question leaves its parents working, and the machine with them
        with (machinelease.given_back(ctx) if ctx.depth == 0 else nullcontext()):
            answer = _await_reply(loop, ctx.root_routine_dir, d.qid, d.qtype,
                                  deadline=started + timeout_min * 60, poll_s=poll_s)
    except RunAborted:
        _leave_open(ctx, d)     # the run dies but the decision survives, for the next run
        raise
    finally:
        ctx.credit_suspended(time.monotonic() - started)
        ctx.write_status("running", question=None)
    if answer is None:
        _leave_open(ctx, d)
        return d.seen(timed_out=True, **d.proof_field, timeout_min=timeout_min,
                      **d.default_field)
    if answer.get("defer"):     # parked from the Decisions page: exactly like a timeout
        _leave_open(ctx, d)
        return d.seen(deferred_by_user=True, **d.proof_field, **d.default_field)
    return _answered(loop, d, answer)


def _await_reply(loop, qdir: Path, qid: str, qtype: str, *, deadline: float,
                 poll_s: float) -> dict | None:
    """The reply that ends the wait, or None when the deadline passes first. Raises RunAborted
    the moment the run is stopped. A reply that does not settle the record is user INPUT: held
    as a delayed message while the wait goes on.
    """
    ctx = loop.ctx
    while time.monotonic() < deadline:
        if loop._aborted():
            raise RunAborted
        answer = questions.take_answer(qdir, qid, loop.consumed_dir)
        if answer is not None and held_not_settled(qtype, answer):
            src = str(answer.get("source", "web"))
            ctx.transcript.event("answer", {"qid": qid, "text": str(answer["text"]),
                                            "source": src, "held": True})
            ctx.user_replies += 1     # held or not, the user spoke
            inbox.file_message(qdir, str(answer["text"]), source=src,
                               via="web")   # the user's own reply to THIS run — live
            continue
        if answer:
            return answer
        time.sleep(poll_s)
    return None


def _answered(loop, d: _Decision, answer: dict) -> dict:
    """What a reply that decides, or asks back, does to the record and tells the run."""
    ctx = loop.ctx
    source = answer.get("source", "web")
    ctx.transcript.event("answer", {"qid": d.qid, "text": answer["text"], "source": source,
                                    "intermediate": bool(answer.get("intermediate")),
                                    **({"decision": answer["decision"]}
                                       if answer.get("decision") else {})})
    ctx.user_replies += 1             # a blocking answer IS the user's next message
    if answer.get("intermediate"):
        _file(ctx, d)       # open again, and not counted as an ask the run gave up waiting on
        loop.dialog_qids[(d.qtype, d.subject)] = d.qid
        return d.seen(dialog=True, user_message=answer["text"], **d.request_field)
    questions.resolve_question(ctx.root_routine_dir, d.qid)
    if d.request:
        verdict = str(answer["decision"])
        grantoverlay.apply_decision(loop, d.request, verdict,
                                    account=str(answer.get("account") or ""))
        return d.seen(answered=True, request=d.request, decision=verdict,
                      result=grantoverlay.observation_text(d.request, verdict))
    return d.seen(answered=True, answer=answer["text"], source=source, **d.proof_field)
