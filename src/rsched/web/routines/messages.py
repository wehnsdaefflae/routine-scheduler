"""One routine's MESSAGES: the four-folder view, and the writes each folder allows
(docs/messages.md).

- inbox — the user's queue: create, edit, delete any waiting `msg-*` file, engine-filed ones
  included. What the next run is told is the user's call until a run drains it.
- outbox — reports this routine's runs filed. A report is the run's utterance, so the one write
  is retracting a delivery nobody has consumed.
- read / received — consumed history, with no write at all.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel

from rsched.messages import channels, inbox
from rsched.messages.reports.ledger import (
    file_report,
    read_reports,
    reports_path,
    retract_report,
)
from rsched.messages.reports.threads import ThreadCapError
from rsched.readmodels import messages
from rsched.runs.conversations import attachment_note
from rsched.web.files.attachments import save_attachments

from .lookup import routine_info, server_of
from .queued_messages import (
    MessageBody,
    clean_text,
    required_text,
    rewrite_queued,
    withdraw_queued,
)

router = APIRouter(tags=["messages"])


def _delivery(request: Request, slug: str, via: str) -> str:
    """When this routine reads a message filed on `via`."""
    return channels.delivery(via, live=request.app.state.runner.is_active("routines", slug))


@router.get("/routines/{slug}/messages")
def list_messages(request: Request, slug: str) -> dict:
    info = routine_info(request, slug)
    return messages.build(info.cfg.dir, server_of(request).routines_home)


@router.post("/routines/{slug}/messages")
async def create_message(request: Request, slug: str, text: Annotated[str, Form()] = "",
                         files: Annotated[list[UploadFile] | None, File()] = None) -> dict:
    """Queue a message, with optional file attachments, for the routine's next run.

    Uploads land in the routine's own `attachments/`, where a run's reads resolve them. A file
    with no words is a message: its attachment block becomes the body, because the drain passes
    over a record with an empty `text`. No words and no file is a 400.
    """
    info = routine_info(request, slug)
    rels = await save_attachments(info.cfg.dir, files)
    body = clean_text(text) if rels else required_text(text)
    # the block opens with a blank line to part it from the words above, if there are any
    path = inbox.file_message(info.cfg.dir, (body + attachment_note(rels)).lstrip("\n"),
                              source="web-routine-queue",
                              extra={"attachments": rels} if rels else None)
    return {"ok": True, "id": path.stem, "delivery": _delivery(request, slug, ""),
            "attachments": rels}


class BugReport(BaseModel):
    title: str = ""
    text: str = ""


@router.post("/routines/{slug}/bug-reports")
def create_bug_report(request: Request, slug: str, body: BugReport) -> dict:
    """File the console's report-as-bug as a REPORT addressed to `slug`, in the operator's name.

    A report rather than a message because a bug needs an id, a disposal and an overdue watch;
    `file_report` also delivers it to the inbox, so nothing is filed twice.
    """
    info = routine_info(request, slug)
    text = required_text(body.text)
    title = (body.title.strip() or text.splitlines()[0])[:120]
    try:
        filed = file_report(server_of(request).routines_home, routine="operator",
                            run_id="console", target=slug, target_dir=info.cfg.dir,
                            title=title, detail=text)
    except ThreadCapError as exc:
        raise HTTPException(409, str(exc)) from None
    if filed is None:
        raise HTTPException(503, "the report ledger is busy — try again")
    return {"ok": True, "report": filed[1], "delivery": _delivery(request, slug, "report")}


@router.put("/routines/{slug}/messages/{msg_id}")
def edit_message(request: Request, slug: str, msg_id: str, body: MessageBody) -> dict:
    record = rewrite_queued(routine_info(request, slug).cfg.dir / "inbox", msg_id, body)
    return {"ok": True, "id": msg_id,
            "delivery": _delivery(request, slug, str(record.get("via") or ""))}


@router.delete("/routines/{slug}/messages/{msg_id}")
def delete_message(request: Request, slug: str, msg_id: str) -> dict:
    withdraw_queued(routine_info(request, slug).cfg.dir / "inbox", msg_id)
    return {"ok": True, "id": msg_id}


@router.delete("/routines/{slug}/outbox/{report_id}")
def retract_outbox_report(request: Request, slug: str, report_id: str) -> dict:
    """Retract an addressed report THIS routine filed while its delivery still waits in the
    target's inbox. The ledger is append-only: the row stays and reads `dropped`.
    """
    routine_info(request, slug)
    home = server_of(request).routines_home
    row = next((r for r in read_reports(reports_path(home))
                if str(r.get("id")) == report_id), None)
    if row is None or row.get("routine") != slug:
        raise HTTPException(404, f"{slug!r} has no report {report_id!r}")
    try:
        retract_report(home, report_id)        # re-validates under the ledger lock
    except (LookupError, ValueError) as exc:
        raise HTTPException(409, str(exc)) from None
    return {"ok": True, "id": report_id}
