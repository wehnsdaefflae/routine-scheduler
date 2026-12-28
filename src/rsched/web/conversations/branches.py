"""Branching a conversation: fork it at a turn, hand a branch's result back to its parent, and
the family a page shows.

`rsched/runs/branches.py` owns the mechanics. Both ends are a person's own act — where to split,
and whether a result is worth handing back — so neither ever happens implicitly.
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from rsched.config import load_routine
from rsched.messages import inbox
from rsched.runs import branches, registry
from rsched.runs.registry import TERMINAL_STATES
from rsched.web.routines.lookup import conversation_info
from rsched.web.runs.draining import refuse_while_draining

from .common import list_row, parent_slug

router = APIRouter(tags=["branches"])


class ForkBody(BaseModel):
    """Where to fork, and what the branch is told."""

    turn: int          # the branch inherits the history up to and including this turn
    name: str = ""     # defaults to "<parent> (branch)"
    instruction: str = ""   # a first message: given, the branch starts working at once


class HandBackBody(BaseModel):
    """What the branch concluded — the parent reads this, not the transcript."""

    summary: str


@router.post("/conversations/{slug}/branch")
async def fork(request: Request, slug: str, body: ForkBody) -> dict:
    """Fork this conversation at a settled turn; the original is untouched. With an instruction
    the branch also starts, and `started` says whether it did: an instruction whose wake was
    refused stays queued for the branch's next reply.
    """
    info = conversation_info(request, slug)
    last = info.last_run
    if last and last.state not in TERMINAL_STATES:
        raise HTTPException(409, "this conversation is mid-reply — branch it once the reply "
                                 "has finished, so the fork point is a settled turn")
    text = body.instruction.replace("\r\n", "\n").strip()
    if text:
        refuse_while_draining(request, "the server is restarting — the branch was NOT made. "
                                       "Try again in a moment.")
    try:
        # in a thread: a fork copies every attachment, and this handler is on the loop
        made = await asyncio.to_thread(
            branches.fork_conversation, request.app.state.server, parent_dir=info.cfg.dir,
            parent_slug=slug, at_turn=body.turn, name=body.name)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    out = {"ok": True, "slug": made["slug"], "at_turn": made["at_turn"],
           "kept_events": made["kept_events"], "started": False}
    if not text:
        return out
    inbox.file_message(made["dir"], text, via="conversation")
    cfg, _ = load_routine(made["dir"])
    # a resume, never a fresh fire, which would discard the inherited history
    rid = await request.app.state.runner.resume_terminal(cfg, reason="converse")
    if rid:
        out.update(started=True, run_id=rid)
    return out


@router.post("/conversations/{slug}/handback")
def handback(request: Request, slug: str, body: HandBackBody) -> dict:
    """Hand this branch's result to its parent: the summary as a message, its artifacts as
    files. Two diverged transcripts cannot be merged into one coherent conversation, so the
    parent receives a result and decides what to do with it.
    """
    info = conversation_info(request, slug)
    if not body.summary.strip():
        raise HTTPException(400, "a hand-back needs a summary — that is what the parent reads")
    try:
        out = branches.hand_back(request.app.state.server, branch_dir=info.cfg.dir, slug=slug,
                                 summary=body.summary.strip())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True, **out}


@router.get("/conversations/{slug}/lineage")
def lineage(request: Request, slug: str) -> dict:
    """The conversation it was forked from, with the fork point, and the branches forked off it,
    each with its live state. A deleted parent is still named, `exists: false`: the history came
    from somewhere.
    """
    info = conversation_info(request, slug)
    server = request.app.state.server
    catalog = registry.scan(server, server.conversations_home)
    kids = {s: kid for s, kid in catalog.items() if parent_slug(kid) == slug}
    parent = dict(info.cfg.parent or {})
    origin = parent_slug(info)
    source = catalog.get(origin)
    rows = {s: list_row(kid) for s, kid in kids.items()}
    if source:
        rows[origin] = list_row(source)
    if origin:
        parent |= {"name": (source.cfg.name if source else "") or origin,
                   "exists": source is not None, **branches.live_fields(rows, origin)}
    return {"parent": parent or None,
            "branches": [branches.branch_row(
                {"slug": s, "name": kid.cfg.name or s, "turn": (kid.cfg.parent or {}).get("turn"),
                 "forked": (kid.cfg.parent or {}).get("forked")}, info.cfg.dir, rows)
                for s, kid in kids.items()]}
