"""A person's message to a run, from the run page: files may ride along, exactly as in a
conversation.

A live run reads it at its next turn boundary. For a finished one, `inject` leaves it for the
next run while `converse` resumes this one, so every run is an open-ended conversation.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile

from rsched.config import load_routine
from rsched.core.paths import within
from rsched.messages import channels, inbox
from rsched.permissions.admin import (
    ADMIN_HEADER,
    admin_token_valid,
    clear_admin_marker,
    write_admin_marker,
)
from rsched.runs.conversations import attachment_note
from rsched.runs.registry import TERMINAL_STATES
from rsched.runs.revise import clear_revise_marker, write_revise_marker
from rsched.web.files.attachments import save_attachments

from .lookup import find_run, owner_dir, run_state

router = APIRouter(tags=["run-control"])

Files = Annotated[list[UploadFile] | None, File()]


def _message_text(text: str) -> str:
    """The text as sent, or a 400 when it is blank. Multipart encodes newlines as CRLF."""
    text = text.replace("\r\n", "\n")
    if not text.strip():
        raise HTTPException(400, "empty message")
    return text


async def _file_message(owner: Path, text: str, files: list[UploadFile] | None,
                        via: str) -> None:
    """Put the message into the inbox, its files saved under the owner's `attachments/`: that is
    the run's working directory, so the paths the message carries resolve for its actions.
    """
    rels = await save_attachments(owner, files)
    inbox.file_message(owner, text.rstrip() + attachment_note(rels), via=via,
                       extra={"attachments": rels} if rels else None)


@router.post("/runs/{run_id}/inject")
async def inject(request: Request, run_id: str, text: Annotated[str, Form()],
                 files: Files = None) -> dict:
    """Queue a message for the run, or for the routine's next one when it has ended."""
    _, run_dir = find_run(request, run_id)
    text = _message_text(text)
    state = run_state(run_dir)
    await _file_message(owner_dir(run_dir), text, files, via="web")
    return {"ok": True, "delivery": channels.delivery("web", live=state not in TERMINAL_STATES)}


@router.post("/runs/{run_id}/converse")
async def converse(request: Request, run_id: str, text: Annotated[str, Form()],
                   recipe_edit: Annotated[bool, Form()] = False, files: Files = None) -> dict:
    """Send a message to this run, resuming it in place when it has ended.

    `recipe_edit` lets the resumed leg edit the routine's own recipe; a valid admin token on the
    request gives it the full toolset. Whatever can refuse is checked before the message is
    filed: an error after that reads as "not sent", and every resend would be a duplicate.
    """
    slug, run_dir = find_run(request, run_id)
    text = _message_text(text)
    owner = owner_dir(run_dir)
    ended = run_state(run_dir) in TERMINAL_STATES
    if recipe_edit:
        if not within(request.app.state.server.routines_home, owner):
            raise HTTPException(400, "recipe editing applies to routine runs only")
        if not ended:
            raise HTTPException(409, "recipe editing unlocks when a FINISHED run is "
                                     "resumed — wait for the run to finish")
    if not ended:
        await _file_message(owner, text, files, via="web-converse")
        return {"ok": True, "delivery": "mid-run"}
    runner = request.app.state.runner
    # Nothing re-drives an ended run's inbox after the restart, so a message filed now would
    # strand.
    if getattr(runner, "draining", False):
        raise HTTPException(
            503, "the server is restarting — your message was NOT saved. Resend it once, in a "
                 "moment, after the server is back (repeated resends only pile up duplicates).")
    cfg, _ = load_routine(owner)
    if cfg is None:
        raise HTTPException(404, f"routine {slug!r} not found")
    await _file_message(owner, text, files, via="web-converse")
    if recipe_edit:
        write_revise_marker(run_dir, text.strip())
    # The token is compared here and never reaches the engine, which sees only the marker.
    admin = admin_token_valid(request.headers.get(ADMIN_HEADER))
    if admin:
        write_admin_marker(run_dir)
    rid = None
    try:
        rid = await runner.resume_terminal(cfg, run_dir.name, reason="converse")
    finally:
        # Each marker unlocks the next leg of this run dir, whatever starts it: left behind by a
        # refusal or an error, it would hand a later leg what nobody asked for it.
        if admin and not rid:
            clear_admin_marker(run_dir)
        if recipe_edit and not rid:
            clear_revise_marker(run_dir)
    if not rid:
        why = runner.resume_blocker(cfg, run_dir.name) or "the run is no longer finished"
        raise HTTPException(409, f"could not resume: {why}")
    return {"ok": True, "delivery": "resumed", "run_id": rid}
