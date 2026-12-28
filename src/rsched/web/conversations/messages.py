"""Talking to a conversation: the slash commands it offers, sending a message, and the queue of
messages no reply has consumed yet.

A conversation's one run is continued in place. A message to a live run waits in the inbox for
its next turn boundary; a message to a finished one resumes it. The inbox file is the delivery,
so a queued message can be rewritten or withdrawn until a reply drains it, and the transcript
owns it from then on.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile

from rsched.config import RoutineConfig
from rsched.core.paths import read_json
from rsched.engine.actions.commands import command_catalog
from rsched.library import reads
from rsched.messages import inbox
from rsched.permissions.admin import (
    ADMIN_HEADER,
    admin_token_valid,
    clear_admin_marker,
    write_admin_marker,
)
from rsched.permissions.grantpolicy import load_policy
from rsched.runs import isolation
from rsched.runs.conversations import attachment_note
from rsched.runs.registry import TERMINAL_STATES, RunInfo
from rsched.web.files.attachments import save_attachments
from rsched.web.routines.lookup import conversation_info
from rsched.web.routines.queued_messages import MessageBody, rewrite_queued, withdraw_queued
from rsched.web.runs.draining import NOT_SAVED, UNSAVED, refuse_while_draining

from .common import fire_first_reply

router = APIRouter(tags=["conversations"])

#: The inbox `via` of what a person typed here. Every queue route is narrowed to it, so none of
#: them can touch a question's answer or an engine delivery sharing the inbox.
VIA = "conversation"
@router.get("/conversations/{slug}/commands")
def commands(request: Request, slug: str) -> dict:
    """The composer's command reference and autocomplete: the slash commands this
    conversation's capabilities allow (the engine still enforces at execution) and the utils.
    """
    cfg = conversation_info(request, slug).cfg
    server = request.app.state.server
    policy = load_policy(server.permissions_home, cfg.permissions, cfg.capabilities)
    return command_catalog(policy, reads.utils(server.libraries_home))


@router.post("/conversations/{slug}/message")
async def message(request: Request, slug: str, text: Annotated[str, Form()],
                  command: Annotated[str, Form()] = "",
                  files: Annotated[list[UploadFile] | None, File()] = None) -> dict:
    """File a message, attachments included, and wake the conversation unless a reply is live.
    `command` marks a slash command: the engine EXECUTES it as an action the user authored
    instead of handing it to the model as prose. `id` names the queued message.
    """
    info = conversation_info(request, slug)
    text = text.replace("\r\n", "\n")   # multipart encodes newlines CRLF; \n is canonical
    if not text.strip():
        raise HTTPException(400, "empty message")
    is_command = bool(command.strip())
    last = info.last_run
    was_live = _live(last)
    if not was_live:
        refuse_while_draining(request, NOT_SAVED)
        if why := isolation.refusal(request.app.state.server, info.cfg):
            raise HTTPException(409, f"{UNSAVED} — {why}")
    rels = await save_attachments(info.cfg.dir, files)
    queued = inbox.file_message(info.cfg.dir, text.rstrip() + attachment_note(rels), via=VIA,
                                extra={**({"command": True} if is_command else {}),
                                       **({"attachments": rels} if rels else {})})
    if was_live:
        # Re-read now that the message is down: a run that finished while it was being written
        # will not drain it, so the message has to wake the conversation after all.
        fresh = conversation_info(request, slug).last_run
        if fresh and _live(fresh):
            return {"ok": True, "delivery": "mid-run", "run_id": fresh.run_id,
                    "command": is_command, "id": queued.stem}
        last = fresh or last
    rid = await _wake(request, info.cfg, last)
    return {"ok": True, "delivery": "command" if is_command else "resumed",
            "run_id": rid, "command": is_command, "id": queued.stem}


def _live(run: RunInfo | None) -> bool:
    return run is not None and run.state not in TERMINAL_STATES


async def _wake(request: Request, cfg: RoutineConfig, last: RunInfo | None) -> str:
    """Resume the conversation's run — or fire its first — and return the run id; 409 when the
    runner refuses.

    A valid admin token makes the leg it starts an ADMIN leg through the one-shot marker in the
    run dir. The marker goes again when the wake fails or raises: left behind, it would hand
    a later, tokenless leg the full toolset.
    """
    if last is None:
        rid = await fire_first_reply(request, cfg)
    else:
        admin = admin_token_valid(request.headers.get(ADMIN_HEADER))
        if admin:
            write_admin_marker(last.dir)
        rid = None
        try:
            rid = await request.app.state.runner.resume_terminal(cfg, reason="converse")
        finally:
            if admin and not rid:
                clear_admin_marker(last.dir)
    if not rid:
        raise HTTPException(
            409, "could not wake the conversation (draining, or a reply just started)")
    return rid


@router.get("/conversations/{slug}/messages")
def list_queued(request: Request, slug: str) -> dict:
    """The person's messages no reply has consumed yet, oldest first."""
    info = conversation_info(request, slug)
    records = [(path.stem, read_json(path))
               for path in sorted((info.cfg.dir / "inbox").glob("msg-*.json"))]
    return {"queued": [{"id": msg_id, "text": str(rec.get("text") or ""),
                        "ts": str(rec.get("ts") or ""), "edited": str(rec.get("edited") or ""),
                        "command": bool(rec.get("command")),
                        "attachments": rec.get("attachments") or []}
                       for msg_id, rec in records
                       if isinstance(rec, dict) and rec.get("via") == VIA]}


@router.put("/conversations/{slug}/messages/{msg_id}")
def edit_queued(request: Request, slug: str, msg_id: str, body: MessageBody) -> dict:
    """Rewrite a queued message in place; 404 once a reply has consumed it."""
    info = conversation_info(request, slug)
    rewrite_queued(info.cfg.dir / "inbox", msg_id, body, via=VIA)
    return {"ok": True, "id": msg_id}


@router.delete("/conversations/{slug}/messages/{msg_id}")
def withdraw(request: Request, slug: str, msg_id: str) -> dict:
    """Withdraw a queued message, so the model never sees it; 404 once a reply has consumed it."""
    info = conversation_info(request, slug)
    withdraw_queued(info.cfg.dir / "inbox", msg_id, via=VIA)
    return {"ok": True, "id": msg_id}
