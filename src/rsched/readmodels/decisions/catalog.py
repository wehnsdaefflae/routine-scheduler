"""What is waiting on the operator's decision, across the instance: every home's file-backed
questions plus self-audit's ledger, and the standing proposals beside them.

Whether a question is ANSWERED is derived here once, from the answer waiting in the asker's
inbox, so no surface shows as open what the operator has settled. The console's most-fetched
read model: each home's list is memoized behind `sources.answer_fingerprint`, so a call over
unchanged sources costs one stat pass and a burst of misses computes once.
"""

from __future__ import annotations

from datetime import UTC, datetime
from functools import partial
from pathlib import Path

from rsched.config import ServerConfig
from rsched.core import memo
from rsched.messages import answerfile, decline, patchreceipt, pending, questions
from rsched.runs import registry

from .ledger import audit_decisions
from .sources import answer_fingerprint

#: Settled decisions per routine in the catalog. The archive grows for the life of the instance;
#: the catalog holds its recent tail and the rest stays in `questions/answered/`.
SETTLED_CAP = 25

#: The homes a question can be asked in, by the marker its rows carry, each with the name the
#: runner and the pickup model know it by. A routine's rows carry no marker: `routine` is the key
#: every row names its asker's slug under.
HOME_NAMES = {"routine": "routines", "conversation": "conversations",
              "background": "background"}


def home_kind(row: dict) -> str:
    """Which of `HOME_NAMES` a question row was asked in."""
    if row.get("background"):
        return "background"
    return "conversation" if row.get("conversation") else "routine"


def _home_dir(server: ServerConfig, kind: str) -> Path:
    return {"routine": server.routines_home, "conversation": server.conversations_home,
            "background": server.background_home}[kind]


def record_dir(server: ServerConfig, row: dict) -> Path:
    """The asker's own directory — whose `inbox/` and `questions/pending/` the engine behind a
    question row actually polls.
    """
    return _home_dir(server, home_kind(row)) / str(row["routine"])


def open_decisions(server: ServerConfig) -> list[dict]:
    """Every QUESTION-shaped decision across the instance, in one shape: open, answered and not
    yet consumed, and the recent settled ones. One snoozed into the future carries
    `snoozed: True`: hidden by default on the operator's surfaces, still open to runs.

    Queued proposals are a second record shape (`open_proposals`) and stay out of this list, so
    a surface that COUNTS what waits on a person reads both.
    """
    items = file_backed_questions(server) + audit_decisions(server)
    now = datetime.now(UTC)
    for item in items:
        if snooze_active(item.get("snoozed_until"), now):
            item["snoozed"] = True
    return items


def open_proposals(server: ServerConfig) -> list[dict]:
    """Every standing PROPOSAL (`messages/pending.py`), oldest first, reused while the queue
    directory is unchanged — every write to the queue moves its mtime.
    """
    queue = pending.pending_dir(server.routines_home)
    return memo.memoized(f"decisions:proposals:{queue}", [queue],
                         partial(pending.load_all, server.routines_home))


def file_backed_questions(server: ServerConfig) -> list[dict]:
    """Every question kept as a record of its own, across all three homes."""
    return [q for kind in HOME_NAMES for q in _home_questions(server, kind)]


def find_question(server: ServerConfig, qid: str) -> dict | None:
    """The file-backed row for `qid`, or None. A ledger decision is not here: it has no record,
    so it can be neither snoozed nor deferred.
    """
    return next((q for q in file_backed_questions(server) if q.get("qid") == qid), None)


def snooze_active(snoozed_until: object, now: datetime) -> bool:
    """Whether a record's `snoozed_until` is still ahead of `now`; an unreadable one is not."""
    if not snoozed_until:
        return False
    try:
        until = datetime.fromisoformat(str(snoozed_until))
    except ValueError:
        return False
    if until.tzinfo is None:
        until = until.replace(tzinfo=UTC)
    return until > now


def _home_questions(server: ServerConfig, kind: str) -> list[dict]:
    """One home's questions, reused while nothing that can change them moved. The caller gets
    its own copy.
    """
    home = _home_dir(server, kind)
    return memo.memoized_on(f"decisions:{kind}:{home}", partial(answer_fingerprint, home),
                            lambda: _walk_home(server, kind, home))


def _walk_home(server: ServerConfig, kind: str, home: Path) -> list[dict]:
    """One home's questions, read off its catalog: each asker's live blocking question, its
    pending records, then its settled tail.
    """
    marker = {} if kind == "routine" else {kind: True}
    out: list[dict] = []
    for info in registry.scan(server, home).values():
        owner = ({"owner": str(info.cfg.owner.get("slug") or "")}
                 if kind == "background" and isinstance(info.cfg.owner, dict) else {})
        live = _live_question(info)
        blocking = str(live.get("qid")) if live else None
        # a live blocking question has a durable record too: it is one question, shown once
        waiting = ([live] if live else []) + [
            _pending_question(info, q) for q in info.open_questions
            if str(q.get("qid")) != blocking]
        out += [_mark_answered(info.cfg.dir, {**q, **marker, **owner}) for q in waiting]
        out += [{**rec, "routine": info.slug, "mode": "deferred", "settled": True, **marker}
                for rec in questions.answered_questions(info.cfg.dir)[:SETTLED_CAP]
                if str(rec.get("qid")) != blocking]
    return out


def _live_question(info: registry.RoutineInfo) -> dict | None:
    """The question the asker's live run is parked on, or None."""
    run = info.active_run
    if run is None or not run.question:
        return None
    return {**run.question, "routine": info.slug, "mode": "blocking", "run_id": run.run_id,
            "run_state": run.state, "asked": run.question.get("asked") or run.ts}


def _pending_question(info: registry.RoutineInfo, record: dict) -> dict:
    """A pending record as a row, linked to the run that filed it while that run's dir exists,
    so a stale question can be read against what its run did. A `blocking` record with no live
    run behind it is just deferred now.
    """
    mode = record.get("mode", "deferred")
    row = {**record, "routine": info.slug, "mode": "deferred" if mode == "blocking" else mode}
    run = registry.run_at(info.cfg.dir, info.slug, str(record.get("asked") or ""))
    if run:
        row.setdefault("run_id", run.run_id)
        row["run_state"] = run.state
    return row


def _mark_answered(asker_dir: Path, row: dict) -> dict:
    """`row` with what the operator's answer says, once one waits in the asker's inbox: its
    words and source, whether he declined, and what became of the `config_patch` it carried.

    An absent patch verdict stays absent: nobody has ruled on it, which is neither applied nor
    dismissed.
    """
    answer = answerfile.read(asker_dir, str(row.get("qid")))
    if "text" not in answer:
        return row
    row |= {"answered": True, "answer": answer["text"],
            "answer_source": answer.get("source", "web")}
    if patchreceipt.APPLIED in answer:
        row[patchreceipt.APPLIED] = bool(answer[patchreceipt.APPLIED])
    if answer.get(patchreceipt.DISMISSED):
        row[patchreceipt.DISMISSED] = True
    return decline.carry(row, answer)
