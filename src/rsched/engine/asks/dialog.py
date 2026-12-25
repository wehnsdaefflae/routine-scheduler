"""The decisions an ASK-BACK left open: how they are reported, superseded and re-keyed on resume.

An ask-back replies to a blocking decision without deciding it. The record stays open, keyed in
`loop.dialog_qids` by what the decision is ABOUT — `(type, subject)` — and the next decision filed
for the same pair is the re-submission it asked for: that one supersedes the open record, and
nothing else can.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rsched.messages import questions

if TYPE_CHECKING:
    from pathlib import Path


def still_pending(ask: dict) -> dict:
    """The fields an UNSETTLED decision puts on the observation of the action that asked: its
    record, and after an ask-back the operator's words. One shape for every consumer, so the
    renderer (`observations.asks.dialog_reply`) finds the words whoever asked.
    """
    out: dict = {"pending_approval": True, "qid": ask.get("qid")}
    if ask.get("dialog"):
        out.update(dialog=True, user_message=str(ask.get("user_message") or ""))
    return out


def supersede(loop, qdir: Path, key: tuple[str, str]) -> None:
    """Drop the record an ask-back left open on `key`, now that its re-submission is filed.
    Called after the filing, so an ask refused before it files costs no open decision.
    """
    if old := loop.dialog_qids.pop(key, None):
        questions.resolve_question(qdir, old)


def rebuild_dialogs(loop, events: list[dict]) -> None:
    """Re-key, on a resumed leg, every record an ask-back left OPEN, so the re-submission
    supersedes it whatever leg it lands in.

    Read from the WHOLE transcript, not the guard scope: a record is open until settled or
    superseded, in whatever reply. The newest per `(type, subject)` wins, and only a record
    still pending on disk is kept.
    """
    asked: dict[str, tuple[str, str]] = {}
    for ev in events:
        payload = ev.get("payload") or {}
        qid = str(payload.get("qid") or "")
        if ev.get("type") == "question" and qid:
            asked[qid] = (str(payload.get("type") or "question"), str(payload.get("subject") or ""))
        elif ev.get("type") == "answer" and payload.get("intermediate") and qid in asked:
            loop.dialog_qids[asked[qid]] = qid
    pending = loop.ctx.root_routine_dir / "questions" / "pending"
    loop.dialog_qids = {key: qid for key, qid in loop.dialog_qids.items()
                        if (pending / f"{qid}.json").is_file()}
