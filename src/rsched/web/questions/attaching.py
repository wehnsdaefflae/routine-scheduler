"""The FILES an operator's answer carries: the upload door, and what the answer route may name.

A decision is often about a thing rather than about words — "which of these crops", "is this the
right socket" — and the obvious reply is a photograph of it. So an answer takes attachments, and
they are delivered exactly the way a message's are: stored by the one saver of uploads
(`web/files/attachments.save_attachments`) under the ASKER's own `attachments/`, where the run's
`read_file` and `view_image` already resolve them, and named on the answer record so the engine
hands them to the model as sight (`engine/loop/feeds.inject_user_message`).

Two steps, as on the Run-now path that uploads a file before it fires the run: the console POSTs
the files here, then names the returned rels in the answer. The answer route never takes a
multipart body of its own — every surface that answers shares one JSON shape.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Request, UploadFile

from rsched.readmodels.decisions.catalog import record_dir
from rsched.web.files.attachments import save_attachments

from .records import standing_record

router = APIRouter()

#: Where an answer's uploads live. The one prefix this door writes and the answer route accepts:
#: `attachments/` is served raw and is never deletable from the console, which is what an upload
#: of the operator's own must be.
PREFIX = "attachments/"


@router.post("/questions/{qid}/attachments")
async def attach_to_answer(request: Request, qid: str,
                           files: Annotated[list[UploadFile] | None, File()] = None) -> dict:
    """Store the files an answer to `qid` will carry and return their `attachments` rels.

    The question must still stand: uploading into the directory of a withdrawn or unknown
    decision would leave bytes nobody ever reads.
    """
    if not files:
        raise HTTPException(400, "no files")
    match = standing_record(request.app.state.server, qid)
    rels = await save_attachments(record_dir(request.app.state.server, match), files)
    return {"ok": True, "qid": qid, "attachments": rels}


def accepted(routine_dir: Path, rels: list[str]) -> list[str]:
    """The rels an answer may name, for the asker at `routine_dir` — every one of them an upload
    this door stored, proven by the file being there.

    It is not a traversal check standing alone: `attachments/` is the only prefix, and the file
    must exist under it. A rel naming anything else is a 400, because the alternative is an
    answer that promises the run a file it will not find.
    """
    out: list[str] = []
    for raw in rels:
        rel = str(raw).strip().replace("\\", "/")
        if not rel.startswith(PREFIX) or ".." in rel.split("/") or rel.endswith("/"):
            raise HTTPException(400, f"an answer's attachment lives under {PREFIX!r} — "
                                     f"{rel!r} does not")
        if not (routine_dir / rel).is_file():
            raise HTTPException(400, f"no uploaded file {rel!r} — POST it to "
                                     f"/api/questions/{{qid}}/attachments first")
        out.append(rel)
    return out
