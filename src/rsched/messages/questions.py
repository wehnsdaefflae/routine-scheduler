"""A routine's QUESTION records: the asks a run filed, their answers, and the archive of both.

    questions/pending/<qid>.json    an open ask                          (`file_question`)
    inbox/answer-<qid>.json         its answer, until a run takes it     (`answerfile`)
    questions/answered/<qid>.json   the ask and what became of it        (the archive)

The archive row is written before a run takes an answer by RENAME, so a decision stays readable
and amendable afterwards. A HELD answer is never taken by a run; a withdrawn card is archived
without an answer and is never delivered or revised.
"""

from __future__ import annotations

import logging
from pathlib import Path

from rsched.core.ids import now_iso
from rsched.core.paths import atomic_write_json, read_json

from . import answerfile, askclass, decline, patchreceipt, proofs, withdraw
from .inbox import consume

log = logging.getLogger("rsched.inbox")

#: What `_archive_answer` adds to an ask. Stripped, the archive row is the ask again.
_ANSWER_KEYS = ("answered", "answer", "answer_source", "answered_ts", "consumed",
                "first_consumed", "revised", "decision")


def pending_dir(routine_dir: Path) -> Path:
    """Where this routine's open asks live."""
    return routine_dir / "questions" / "pending"


def archive_dir(routine_dir: Path) -> Path:
    """Where this routine's settled asks live — one row per question, answered or withdrawn."""
    return routine_dir / "questions" / "answered"


# ---- the ask --------------------------------------------------------------------------------

def file_question(routine_dir: Path, qid: str, question: str, options: list[str],  # noqa: PLR0913 — the ONE record shape: every field is a documented key of it, keyword-only
                  asked_ts: str, *, mode: str = "deferred", qtype: str = "question",
                  default: str = "", expires: str = "", config_patch: dict | None = None,
                  config_target: str = "", request: list[str] | None = None,
                  report: str = "", report_target: str = "", batch: str = "",
                  blocks_work: object = False, proof: dict | None = None,
                  supersedes: list[str] | None = None) -> Path:
    """The ONE decision record every kind of required user feedback funnels into — plain asks,
    util approvals and access requests, deferred and blocking alike.

    `expires` — when a blocking ask's run continues without an answer. `config_patch` — the
    change a one-click apply would make, for `config_target` when that is another routine.
    `request` (grant-entity ids) makes an ACCESS REQUEST whose answer carries a `decision`.
    `report` / `report_target` mark a decision a report raised: the id its answer is relayed
    under and who owes the work. `batch` groups the records of ONE `ask_user` action.
    `supersedes` names the open decisions this one replaces. `proof` is, per option, what
    would have to be true for its answer to have been carried out (`proofs`). Every record
    carries its CLASS (`askclass.of`, `blocks_work` overriding), which is orthogonal to `mode`.
    An optional key is absent rather than empty.
    """
    record: dict = {"qid": qid, "question": question, "options": options,
                    "asked": asked_ts, "mode": mode, "type": qtype,
                    "class": askclass.of(request=request, blocks_work=blocks_work)}
    if batch:
        record["batch"] = batch
    if default:
        record["default"] = default
    if expires:
        record["expires"] = expires
    if config_patch:
        record["config_patch"] = config_patch
    if supersedes:
        record["supersedes"] = list(supersedes)
    if config_target:
        record["config_target"] = config_target
    if proof:
        record["proof"] = proofs.filed(proof)
    if request:
        record["request"] = list(request)
    if report:
        record["report"] = report
        if report_target:
            record["report_target"] = report_target
    path = pending_dir(routine_dir) / f"{qid}.json"
    atomic_write_json(path, record)
    return path


def open_questions(routine_dir: Path) -> list[dict]:
    """Pending questions. One whose answer already waits in the inbox is flagged `answered:
    True` (answered and queued, not still open); a HELD one also carries `held`, its why.
    """
    pending = pending_dir(routine_dir)
    if not pending.is_dir():
        return []
    out = []
    for path in sorted(pending.glob("*.json")):
        obj = read_json(path)
        if isinstance(obj, dict) and obj.get("question"):
            qid = str(obj.get("qid") or path.stem)
            answer = read_json(answerfile.path(routine_dir, qid))
            if isinstance(answer, dict):
                obj = {**obj, "answered": True,
                       **({"ran_now": answer["ran_now"]} if answer.get("ran_now") else {}),
                       **({"held": answerfile.held(answer)} if answerfile.held(answer) else {})}
            out.append(obj)
    return out


def drop_pending(routine_dir: Path, qid: str) -> None:
    """Take the card out of the open set. A caller that archives the record does so FIRST: a
    card dropped before its archive row exists is a card that silently vanished.
    """
    (pending_dir(routine_dir) / f"{qid}.json").unlink(missing_ok=True)


def resolve_question(routine_dir: Path, qid: str) -> None:
    """Drop the pending record, best-effort — the decision was made, or a re-ask replaced it."""
    try:
        drop_pending(routine_dir, qid)
    except OSError:
        pass


# ---- the answer, delivered to a run -----------------------------------------------------------

def take_answer(routine_dir: Path, qid: str, consumed_dir: Path) -> dict | None:
    """The answer record for one question, consumed on read, or None when none may be read.
    A defer marker (`{"defer": true}`) is returned like an answer: the caller unblocks without
    a decision.
    """
    path = answerfile.path(routine_dir, qid)
    obj = read_json(path)
    if not answerfile.readable(obj) or answerfile.held(obj):
        return None
    consume(path, consumed_dir)
    return obj if isinstance(obj, dict) else None


def collect_deferred_answers(routine_dir: Path, consumed_dir: Path,
                             *, own_run_ts: str | None = None) -> list[dict]:
    """Match every waiting answer to its question, archive and consume both, and return one
    PAIR per answer: `{"qid", "question", "answer"}` plus the verdicts it carries — the patch
    receipt, a decline, the decision's proof with the chosen option moved on — and, for an
    access request, `request`, `decision` and `account`; `revised` marks an amended answer.
    `attachments` are the files the answer came with (`web/questions/attaching.py`), which the
    delivering door turns into media the model can SEE, as it does a message's.

    With `own_run_ts` (a RESUMED leg) only answers to that run's own questions are taken;
    another run's answer waits for the next fresh run. A held answer, and an answer to no
    question of this routine, are left alone.
    """
    inbox = routine_dir / "inbox"
    if not inbox.is_dir():
        return []
    pairs: list[dict] = []
    for path in sorted(inbox.glob("answer-*.json")):
        obj = read_json(path)
        if isinstance(obj, dict) and obj.get("defer") and "text" not in obj:
            consume(path, consumed_dir)   # a defer marker that outlived the run it targeted
            continue
        if not isinstance(obj, dict) or "text" not in obj:
            log.warning("inbox: answer file %s is unreadable or has no text — skipping it",
                        path.name)
            continue
        if answerfile.held(obj):
            continue    # it waits for the operator's deliver or settle, never for a run
        qid = str(obj.get("qid") or path.stem.removeprefix("answer-"))
        if own_run_ts is not None and not qid.startswith(f"q-{own_run_ts}-"):
            continue
        qfile = pending_dir(routine_dir) / f"{qid}.json"
        raw = read_json(qfile)
        was_pending = isinstance(raw, dict)
        # No pending record is not "no question": an answer filed after a run consumed the
        # first one is the operator's latest word, and the archive still holds the ask.
        q = raw if isinstance(raw, dict) else _reanswered(routine_dir, qid)
        if q is None:
            # Someone else's — e.g. a blocking ask of this very run, whose record lives in
            # the run's status.json.
            continue
        pair = {"qid": qid, "question": q.get("question", "?"), "answer": str(obj["text"])}
        if obj.get("attachments"):
            # the files the operator answered WITH: delivered like a message's, as sight
            pair["attachments"] = [str(r) for r in obj["attachments"]]
        patchreceipt.carry(pair, obj)
        decline.carry(pair, obj)
        # ONE answered map, for the run's pair AND for the archive row. Computed onto the pair
        # alone, the archive kept `proofs.filed()` — every option `open` — so no answered
        # record on this instance ever reached `in_progress` and the nightly sweep, which
        # looks for exactly that, moved nothing (F1124).
        answered_proof = proofs.answered(q.get("proof") or {}, str(obj["text"]).strip())
        q = {**q, "proof": answered_proof} if answered_proof else q
        proofs.carry(pair, q)
        if q.get("request") and obj.get("decision"):
            pair["request"] = [str(r) for r in q["request"]]
            pair["decision"] = str(obj["decision"])
            if obj.get("account"):
                pair["account"] = str(obj["account"])
        if obj.get("revised"):
            pair["revised"] = True
        pairs.append(pair)
        _archive_answer(routine_dir, q, obj)
        consume(path, consumed_dir)
        if was_pending:
            resolve_question(routine_dir, qid)
    return pairs


def verdict_lines(pair: dict) -> str:
    """Every verdict an answer pair carries, as indented continuation lines under its `A:`
    line, or "" — ONE order for every door that delivers an answer to a run: what happened to
    the change, whether the answer was a refusal, whether the decision is settled by it.
    """
    lines = (patchreceipt.digest_line(pair), decline.digest_line(pair), proofs.digest_line(pair))
    return "".join(f"\n  {line}" for line in lines if line)


# ---- the archive ------------------------------------------------------------------------------

def _archived_ask(routine_dir: Path, qid: str) -> dict | None:
    """The archived record of `qid` when it holds an ask, else None."""
    archived = read_json(archive_dir(routine_dir) / f"{qid}.json")
    return archived if isinstance(archived, dict) and archived.get("question") else None


def _ask_of(archived: dict) -> dict:
    """The archived record stripped back to the ask it was filed as."""
    return {k: v for k, v in archived.items() if k not in _ANSWER_KEYS}


def _reanswered(routine_dir: Path, qid: str) -> dict | None:
    """The ASK behind an answer whose pending record is already gone, from the archive — or
    None when nothing was asked under this qid, or the asking routine withdrew the card: that
    row is the withdrawal, and delivering an answer would overwrite the one record of it.
    """
    archived = _archived_ask(routine_dir, qid)
    if archived is None or withdraw.withdrawn(archived):
        return None
    return _ask_of(archived)


def _archive_answer(routine_dir: Path, question: dict, answer: dict,
                    *, settled_by: str = "") -> Path:
    """Write the ask and its answer as ONE archive row, before consumption destroys the pair.

    Rewritten in place on a revision — one question, one row — keeping the ORIGINAL settlement
    time: the decision was made then, and only its wording moved.
    """
    qid = str(question.get("qid") or answer.get("qid") or "")
    path = archive_dir(routine_dir) / f"{qid}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    prior = read_json(path)
    record = {**question, "qid": qid,
              "answered": True,
              "answer": str(answer.get("text") or ""),
              "answer_source": str(answer.get("source") or "web"),
              "answered_ts": str(answer.get("ts") or ""),
              "consumed": now_iso()}
    if answer.get("decision"):
        record["decision"] = str(answer["decision"])
    # The settled card is rebuilt from this row once a run has consumed the answer, so the
    # decline and the patch verdict ride along.
    decline.carry(record, answer)
    patchreceipt.carry(record, answer)
    if isinstance(prior, dict) and prior.get("consumed"):
        record["first_consumed"] = str(prior.get("first_consumed") or prior["consumed"])
        record["revised"] = True
    if settled_by:
        record["settled_by"] = settled_by
    atomic_write_json(path, record)
    return path


def answered_questions(routine_dir: Path) -> list[dict]:
    """Every archived question of this routine, newest first: the ask plus its answer, its
    source and when a run took it — or the stamp of its withdrawal.
    """
    adir = archive_dir(routine_dir)
    if not adir.is_dir():
        return []
    out = [obj for path in adir.glob("*.json")
           if isinstance(obj := read_json(path), dict) and obj.get("question")]
    out.sort(key=lambda r: str(r.get("consumed") or ""), reverse=True)
    return out


def revise_answer(routine_dir: Path, qid: str, text: str) -> Path:
    """Amend an answer the user already gave.

    Still queued: the waiting answer is rewritten, and the next run sees only the new text.
    Already consumed: the ask is restored from the archive and the amendment queued for the
    NEXT run, marked `revised` — a correction no run reads is not a correction.

    Raises LookupError when no answer is on record under this qid — inventing one would put
    words in the user's mouth — or the asking routine withdrew the card.
    """
    waiting = read_json(answerfile.path(routine_dir, qid))
    if isinstance(waiting, dict) and "text" in waiting:
        return answerfile.write(routine_dir, qid,
                                {**waiting, "text": text, "ts": now_iso(), "revised": True})
    archived = _archived_ask(routine_dir, qid)
    if archived is None:
        raise LookupError(f"no answer on record for {qid!r} — nothing to revise")
    if withdraw.withdrawn(archived):
        raise LookupError(f"{qid} was withdrawn by the routine that asked — there is no "
                          f"answer on record to revise")
    pending = pending_dir(routine_dir) / f"{qid}.json"
    pending.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(pending, _ask_of(archived))
    return answerfile.write(routine_dir, qid,
                            {"text": text, "revised": True,
                             "source": str(archived.get("answer_source") or "web")})


def settle(routine_dir: Path, qid: str) -> bool:
    """Settle an answered decision WITHOUT a run reading it — the operator's act on an answer
    no run will take. Exactly what a run's consumption does (archive the pair, consume the
    answer, drop the pending record), with the row marked `settled_by: operator`. False when
    the ask or its answer is gone.
    """
    pending = pending_dir(routine_dir) / f"{qid}.json"
    answer_path = answerfile.path(routine_dir, qid)
    question, answer = read_json(pending), read_json(answer_path)
    if not isinstance(question, dict) or not isinstance(answer, dict) or "text" not in answer:
        return False
    _archive_answer(routine_dir, question, {**answer, "qid": qid}, settled_by="operator")
    run_dir = routine_dir / "runs" / str(question.get("asked") or "")
    consume(answer_path, (run_dir if run_dir.is_dir() else routine_dir / "questions") / "consumed")
    pending.unlink(missing_ok=True)
    return True


def archive_withdrawn(routine_dir: Path, qid: str, question: dict, event: dict,
                      *, key: str = withdraw.RETRACTED) -> Path:
    """Move one OPEN record into the archive as withdrawn, under `key` (`withdraw.RETRACTED` or
    `withdraw.SUPERSEDED_BY`) with its stamp, and return the row's path.

    `answered` is deliberately absent: a row claiming an answer would offer a revise control
    over words nobody gave. Raises ValueError rather than overwrite a row that holds a real
    answer — the archive is the only remaining copy of it.
    """
    path = archive_dir(routine_dir) / f"{qid}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    prior = read_json(path)
    if isinstance(prior, dict) and prior.get("answered"):
        raise ValueError(f"{qid} already has an answer on record — it is settled, "
                         f"not withdrawable")
    atomic_write_json(path, {**question, "qid": qid, withdraw.WITHDRAWN: True, key: event,
                             "consumed": event["ts"]})
    return path
