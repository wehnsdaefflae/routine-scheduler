"""What became of the `config_patch` of a question that was ALREADY answered — both verdicts.

Two routes, one act each, neither of them an answer: `patch-applied` (the apply button applied
it) and `patch-dismissed` (the operator decided against it). The second is what gives the
unapplied state an exit; without it the only recorded outcomes were "applied" and a `false`
that cannot be told apart from nobody having looked.

R2189's ruling keeps a patch-carrying card — and its `approve & apply` button — alive after a
prose answer, so *answer, read the warning, then click apply* is the DESIGNED order. On that
order the button posts no answer at all: re-filing one would overwrite the operator's own
words and resurrect a settled record. So the answer already on disk kept saying
`config_patch_applied: false` while the patch was live.

That was harmless while nothing read the field. R2778 makes the asking RUN read it
(`messages/questions` → `engine/prompt/composer`), and a run told "NOT APPLIED" about a patch
that IS applied is worse off than the run that was told nothing. Hence this: the button
reports the apply, and the record is corrected.

It corrects the record and nothing else — no answer text is touched, no settled card is
re-opened, no config is written (the PATCH route the button already called is the only
config writer). Both copies move: the queued answer file a run has yet to consume, and the
durable archive (`questions/answered/`) the Decisions page reads once a run has.

Its own module because `api_questions.py` is at its size ceiling (tests/size_ratchet.json),
where the house rule is that an addition goes in its own file — and because this is one
narrow act with its own reason, not part of the answer protocol.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from rsched.core.paths import atomic_write_json, read_json
from rsched.messages import answerfile, patchreceipt
from rsched.readmodels.decisions.decisions_read import find_question

from .api_questions import _announce_answer, _answered_record_dir

router = APIRouter(tags=["questions"])


def _correct(request: Request, qid: str, verdict) -> dict:
    """Write one patch VERDICT onto an answer already filed, on both copies.

    `verdict` turns the question record into the fields to write (`patchreceipt.receipt` for an
    apply, `patchreceipt.dismissal` for a refusal). One body because the two dispositions differ
    only in the words they record: each finds the same record, refuses the same way when there
    is no patch to report on, moves the same two copies, and announces the same way.
    """
    server = request.app.state.server
    routine, routine_dir = _answered_record_dir(server, qid)
    archive = routine_dir / "questions" / "answered" / f"{qid}.json"
    found = find_question(server, qid)
    match = found if isinstance(found, dict) else read_json(archive)
    if not isinstance(match, dict) or not match.get("config_patch"):
        raise HTTPException(400, f"question {qid!r} carries no config_patch to report on")
    fields = verdict(match)
    touched: list[str] = []
    # The queued answer goes through its one writer, which rewrites a file that is still
    # there and creates nothing: correcting an answer a run already drained would otherwise
    # re-file it, and the next run would read a settled decision as fresh (D143).
    if answerfile.update(routine_dir, qid, fields) is not None:
        touched.append(answerfile.path(routine_dir, qid).name)
    record = read_json(archive)
    if isinstance(record, dict) and record:
        atomic_write_json(archive, {**record, **fields})
        touched.append(archive.name)
    if not touched:
        raise HTTPException(404, f"no answer on record for {qid!r}")
    _announce_answer(request, qid, routine)
    return {"ok": True, "routine": routine, "recorded": touched, **fields}


@router.post("/questions/{qid}/patch-applied")
def record_patch_applied(request: Request, qid: str) -> dict:
    """Record that `qid`'s `config_patch` was applied, on an answer that is already filed."""
    return _correct(request, qid, lambda match: patchreceipt.receipt(match, applied=True))


@router.post("/questions/{qid}/patch-dismissed")
def record_patch_dismissed(request: Request, qid: str) -> dict:
    """Record that `qid`'s `config_patch` was DECIDED AGAINST — the patch's other exit.

    The apply route above exists because an answered card's patch verdict has to be correctable
    without re-answering. This one exists because the verdict has a second value, and without it
    "answered, patch not applied" is a state nothing can leave: the operator who refuses a patch
    in prose leaves a record that reads exactly like the oversight this whole field was added to
    catch, and a surface that lists those rows would list his deliberate refusals for ever.

    It writes no config and applies nothing — the opposite of applying is not an act on the
    config at all. It touches no answer text and re-opens nothing settled, exactly as the apply
    route does not: the operator has spoken; what is recorded here is only what became of the
    patch his answer carried.
    """
    return _correct(request, qid, patchreceipt.dismissal)
