"""A routine's FILES: which bytes under its directory a person may look at or change from the
console. Not all of them:

- the deliverable dirs (`artifacts.ARTIFACT_DIRS`) are served raw and deletable;
- `attachments/`, what the user uploaded with a message, is served raw and never deletable;
- any text file reads as JSON, and is writable unless a validated owner holds it
  (`NOT_EDITABLE_HERE`).
"""

from __future__ import annotations

import os

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel

from rsched.core.paths import resolve_rel
from rsched.execution import scripts
from rsched.settings import pending_edits
from rsched.web.files import artifacts, containment

from .busy import queue_or_apply
from .lookup import routine_info, server_of

router = APIRouter(tags=["routines"])


@router.get("/routines/{slug}/artifacts")
def list_artifacts(request: Request, slug: str) -> list[dict]:
    """Everything under the routine's deliverable dirs, newest first."""
    return artifacts.list_artifacts(routine_info(request, slug).cfg.dir)


@router.delete("/routines/{slug}/artifacts")
def delete_artifact(request: Request, slug: str, path: str) -> dict:
    """Remove one artifact. Deliverable dirs only."""
    return artifacts.delete_artifact(routine_info(request, slug).cfg.dir, path)


# The two raw routes stay two, so that each admits exactly one kind of file: a deliverable the
# routine wrote, or an upload the user made.


@router.get("/routines/{slug}/artifact")
def get_artifact(request: Request, slug: str, path: str) -> Response:
    """Serve one file from the deliverable dirs raw."""
    return artifacts.serve_file(routine_info(request, slug).cfg.dir, path)


@router.get("/routines/{slug}/attachment")
def get_attachment(request: Request, slug: str, path: str) -> Response:
    """Serve one file the user attached to a message raw, from `attachments/` and nothing else:
    a jailed util may write there, and a traversal out of it would read the routine's config.
    """
    return artifacts.serve_file(routine_info(request, slug).cfg.dir, path,
                                subdirs=("attachments",))


@router.get("/routines/{slug}/file")
def get_routine_file(request: Request, slug: str, path: str) -> dict:
    """One file under the routine dir as text. Opened through `containment.open_within`, so the
    containment is proven on the file actually read: this route answers the routine token, and a
    util racing a symlink into its own dir must not get the console to read past its jail.
    """
    info = routine_info(request, slug)
    try:
        fd = containment.open_within(resolve_rel(info.cfg.dir, path), [info.cfg.dir])
    except OSError as exc:              # outside the dir, missing, or not a regular file
        raise HTTPException(404, str(exc)) from exc
    with os.fdopen(fd, encoding="utf-8") as fh:
        try:
            return {"path": path, "content": fh.read()}
        except UnicodeDecodeError as exc:
            raise HTTPException(400, f"{path!r} is not a UTF-8 text file") from exc


@router.get("/routines/{slug}/scripts")
def list_routine_scripts(request: Request, slug: str) -> dict:
    """The routine's own scripts, `{name, summary, usage}` each — the catalog the engine shows
    the run. A script whose header does not parse is still listed, with an empty summary.
    """
    return {"scripts": scripts.list_scripts(routine_info(request, slug).cfg.dir)}


class RoutineFileBody(BaseModel):
    path: str
    content: str


#: Files this endpoint may NOT write, and who owns each: a raw text PUT would be a second writer
#: around the owner's validation. For `routine.yaml` it would skip the patch model, the permission
#: floor, the rescan and the note to a live run. An entry ending in "/" claims its subtree.
NOT_EDITABLE_HERE: tuple[tuple[str, str], ...] = (
    ("routine.yaml", "PATCH /api/routines/{slug}"),
    ("state/finish-line.json", "PUT /api/routines/{slug}/finish-line"),
    # the index alone: the notes beside it have no other surface a person can edit them on
    (".memory/INDEX.md", "the engine (memory_write keeps it, one line per note's `about`)"),
    ("LEDGER.md", "the engine (one entry per finished run, from its finish summary)"),
    (".jobs/", "the engine (change a job on the Jobs panel)"),
    (".ledger/", "the engine (it rotates older LEDGER.md entries there)"),
    (".git/", "git"),
    ("runs/", "the engine"),
    ("inbox/", "the message endpoints"),
    ("questions/", "the Decisions page"),
)


def file_owner(rel: str) -> str:
    """Who owns this relative path, or "" when the file endpoint may write it."""
    norm = rel.strip().replace("\\", "/").removeprefix("./").lstrip("/")
    for name, owner in NOT_EDITABLE_HERE:
        subtree = name.endswith("/")
        if norm == name.rstrip("/") or (subtree and norm.startswith(name)):
            return owner
    return ""


@router.put("/routines/{slug}/file")
def put_routine_file(request: Request, slug: str, body: RoutineFileBody) -> dict:
    """Write one of the routine's recipe files, or queue the write while a run is active. A bad
    or owned path is refused now, not at replay.
    """
    info = routine_info(request, slug)
    try:
        resolve_rel(info.cfg.dir, body.path)
    except PermissionError as exc:
        raise HTTPException(400, str(exc)) from exc
    if owner := file_owner(body.path):
        raise HTTPException(400, f"{body.path} is not editable here — it belongs to {owner}")
    payload = {"path": body.path, "content": body.content}

    def _apply() -> dict:
        # the applier a queued edit is replayed by, so the two cannot land differently
        return {"ok": True, **pending_edits.apply_file(
            info.cfg.dir, payload, server_of(request).routines_home, queued=False)}

    return queue_or_apply(request, info, "file", payload, _apply)
