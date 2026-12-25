"""Accepting a replacement withdraws the cards it names — the operator's half of
`engine/asks/supersede`.

A decision filed with `supersedes` takes the asking routine's own named cards back at filing;
another routine's it only NAMES, because one routine never removes another's question on its own
judgment. The operator's acceptance is that judgment: an answer that picks one of the
replacement's options, or applies its `config_patch`, moves each named card into the archive
as `superseded_by` the replacement — the same record move the supersede route makes, so the
settled card says what took it over and the asking routine's next run reads no answer it never
got.

Not on a decline (its own route), an ask-back, or free text: those are not an acceptance, and
the named card stays open for the operator to settle. A named card answered, withdrawn
or parked on a live run since the filing is left exactly as it is.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import HTTPException, Request

from rsched.messages import answerfile, withdraw
from rsched.readmodels.decisions.decisions_read import _record_dir, find_question

if TYPE_CHECKING:
    from .api_questions import Answer


def accepted(match: dict, body: Answer) -> bool:
    """Does this answer ACCEPT the replacement — an option picked, or its patch applied?"""
    if body.intermediate:
        return False
    return bool(body.config_patch_applied) or str(body.text or "").strip() in (
        match.get("options") or [])


def fold(request: Request, match: dict, qid: str, body: Answer) -> list[str]:
    """Withdraw every open card `match` names in `supersedes`, when `body` accepts it; return
    the qids withdrawn.
    """
    targets = [str(t) for t in match.get("supersedes") or [] if str(t).strip()]
    if not targets or not accepted(match, body):
        return []
    # the withdraw route's record move and the bus announcement, imported here because both
    # modules import api_questions, which imports this one
    from .api_question_withdraw import _move
    from .api_questions import _announce_answer

    server = request.app.state.server
    took = []
    for target in targets:
        found = find_question(server, target)
        if found is None or found.get("mode") == "blocking":
            continue
        routine_dir = _record_dir(server, found)
        if answerfile.path(routine_dir, target).exists():
            continue
        event = withdraw.stamp(f"replaced by {match.get('routine')}'s {qid}, which the "
                               "operator accepted", by=qid)
        try:
            _move(routine_dir, target, found, event, key=withdraw.SUPERSEDED_BY)
        except HTTPException:
            continue
        _announce_answer(request, target, str(found.get("routine") or ""))
        took.append(target)
    return took
