"""What became of the `config_patch` of a question that was ALREADY answered: applied, dismissed.

The apply control stays on a card after a prose answer, and re-filing an answer from it would
overwrite the operator's words. So these routes correct the record and nothing else: no answer
text moves, no settled card re-opens and no config is written. Without the dismissal, a refused
patch would read for ever like one nobody has looked at.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from rsched.core.paths import atomic_write_json, read_json
from rsched.messages import answerfile, patchreceipt, questions
from rsched.readmodels.decisions.catalog import find_question

from .records import announce, answered_dir

router = APIRouter()


@router.post("/questions/{qid}/patch-applied")
def record_patch_applied(request: Request, qid: str) -> dict:
    """Record that the patch was applied."""
    return _record(request, qid, applied=True)


@router.post("/questions/{qid}/patch-dismissed")
def record_patch_dismissed(request: Request, qid: str) -> dict:
    """Record that the operator decided against the patch."""
    return _record(request, qid, applied=False)


def _record(request: Request, qid: str, *, applied: bool) -> dict:
    """Write the verdict onto both copies of the answer: the queued file a run has yet to read,
    and the archive the page reads once a run has.
    """
    server = request.app.state.server
    routine, routine_dir = answered_dir(server, qid)
    archive = questions.archive_dir(routine_dir) / f"{qid}.json"
    match = find_question(server, qid) or read_json(archive)
    if not isinstance(match, dict) or not match.get("config_patch"):
        raise HTTPException(400, f"question {qid!r} carries no config_patch to report on")
    fields = (patchreceipt.receipt(match, applied=True) if applied
              else patchreceipt.dismissal(match))
    recorded: list[str] = []
    if answerfile.update(routine_dir, qid, fields) is not None:
        recorded.append(answerfile.path(routine_dir, qid).name)
    row = read_json(archive)
    if isinstance(row, dict) and row:
        atomic_write_json(archive, {**row, **fields})
        recorded.append(archive.name)
    if not recorded:
        raise HTTPException(404, f"no answer on record for {qid!r}")
    announce(request, qid, routine)
    return {"ok": True, "routine": routine, "recorded": recorded, **fields}
