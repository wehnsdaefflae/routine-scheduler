"""A routine's FILES: its artifacts and its recipe tree, read and written through the web.

Split out of `api_routines.py` when the write guard below pushed it past 440 lines. One
module, because the two halves answer the same question — which bytes under a routine dir a
person may look at or change from the console — and the answer is not "all of them":

- the deliverable dirs (`artifacts.ARTIFACT_DIRS`: artifacts/, reports/, output/) are
  servable raw and deletable, and ONLY those;
- `attachments/` — what the USER uploaded with an inbox message (D275) — is servable raw and
  never deletable from here (a deletable upload is the operator's own words taken out of the
  queue behind the run's back), on its own route so each one admits exactly one dir;
- the recipe tree is readable and writable as JSON, and the files with a validated OWNER are
  refused by name (`NOT_EDITABLE_HERE`).
"""

from __future__ import annotations

import os

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from rsched.core.paths import resolve_rel
from rsched.execution import scripts
from rsched.settings import pending_edits
from rsched.web.files import artifacts

from .routines_common import _info, queue_or_apply

router = APIRouter(tags=["routines"])


@router.get("/routines/{slug}/artifacts")
def list_artifacts(request: Request, slug: str) -> list[dict]:
    """Everything under the routine's deliverable dirs, newest first (the conversations
    panel's counterpart).
    """
    info = _info(request, slug)
    return artifacts.list_artifacts(info.cfg.dir)


@router.delete("/routines/{slug}/artifacts")
def delete_artifact(request: Request, slug: str, path: str) -> dict:
    """Remove one artifact from the sidebar (user order 2026-08-14). Deliverable dirs only."""
    info = _info(request, slug)
    return artifacts.delete_artifact(info.cfg.dir, path)


@router.get("/routines/{slug}/artifact")
def get_artifact(request: Request, slug: str, path: str):
    """Serve one artifact raw (blob-rendered client-side). ONLY the deliverable dirs are
    servable here — routine config/recipe reads stay on the JSON /file endpoint.
    """
    info = _info(request, slug)
    return artifacts.serve_file(info.cfg.dir, path)


@router.get("/routines/{slug}/attachment")
def get_attachment(request: Request, slug: str, path: str):
    """Serve one file the user ATTACHED to an inbox message (D275), so the Messages page can
    show it back: the thumbnail or the open chip fetches this with the auth header and
    renders from a blob URL (the conversation chat's pattern, `components/obs-attachments.js`).

    `attachments/` AND NOTHING ELSE. The confinement is the route — the same property the
    conversation file route has, resolved before the open and proven again on the opened
    descriptor (`artifacts` module docstring), because this dir holds bytes a jailed util may
    write and a traversal out of it would read the routine's own config for whoever asked.
    It stays a route of its own rather than a widening of `artifact` above, so that each one
    admits exactly one dir: a deliverable the ROUTINE wrote, or a file the USER uploaded.
    """
    info = _info(request, slug)
    return artifacts.serve_file(info.cfg.dir, path, subdirs=("attachments",))


@router.get("/routines/{slug}/file")
def get_routine_file(request: Request, slug: str, path: str) -> dict:
    """One file under the routine dir as JSON text — the recipe browser's read. Opened
    through `artifacts.open_within`, so the containment that admits the path is proven on the
    file actually read: this route answers the routine token, and a util racing a symlink
    into its own dir must not get the console to read past its jail.
    """
    info = _info(request, slug)
    try:
        fd = artifacts.open_within(resolve_rel(info.cfg.dir, path), [info.cfg.dir])
    except OSError as exc:              # outside the dir, missing, or not a regular file
        raise HTTPException(404, str(exc)) from exc
    with os.fdopen(fd, encoding="utf-8") as fh:
        try:
            return {"path": path, "content": fh.read()}
        except UnicodeDecodeError as exc:
            raise HTTPException(400, f"{path!r} is not a UTF-8 text file") from exc


@router.get("/routines/{slug}/scripts")
def list_routine_scripts(request: Request, slug: str) -> dict:
    """The routine's own script catalog — `{name, summary, usage}` per `scripts/*.py`.

    Operator order 2026-11-01: "a routine's scripts should have a section in the right
    routine run sidebar". `scripts.list_scripts` already parses each docstring header for
    the engine's own catalog, so the rail reads what a run is told, not a second
    description that can drift from it. A script whose header will not parse still lists
    with an empty summary — discoverability must not depend on hygiene.

    Read LAZILY by the rail (components/runscripts.js), never folded into the run detail:
    most runs' readers never open the section, and `/api/runs/{run_id}` is the payload every
    run page fetches.
    """
    info = _info(request, slug)
    return {"scripts": scripts.list_scripts(info.cfg.dir)}


class RoutineFileBody(BaseModel):
    path: str
    content: str


#: Files under a routine dir that this endpoint may NOT write, and who owns each. The
#: recipe is a routine's own (materialized in) and editable here; everything below has a
#: validated owner, and a raw text PUT is a second writer around it. `routine.yaml` is the
#: sharp one: it would bypass `RoutinePatch`'s `extra="forbid"`, the permission floor,
#: `scheduler.rescan()` and the F337 live-run signal — a typo'd `permisions:`
#: key written verbatim while the fire table stays stale and the live run is told nothing.
NOT_EDITABLE_HERE: tuple[tuple[str, str], ...] = (
    ("routine.yaml", "PATCH /api/routines/{slug}"),
    ("state/finish-line.json", "PUT /api/routines/{slug}/finish-line"),
    # The engine owns `.memory/INDEX.md` (engine/memory/memops.py rebuilds it from each
    # memory_write's `about`) and nothing else under `.memory/` — so INDEX.md is the line, not the
    # tree. Refusing the whole tree would take away the operator's only surface for a memory note
    # and offer nothing in its place.
    (".memory/INDEX.md", "the engine (memory_write keeps it, one line per note's `about`)"),
    # The process record (P1, rsched/runs/runledger.py): one entry per finished run, written from
    # its finish summary — and rotated into `.ledger/` — by the engine alone.
    ("LEDGER.md", "the engine (one entry per finished run, from its finish summary)"),
    (".ledger/", "the engine (it rotates older LEDGER.md entries there)"),
    (".git/", "git"),
    ("runs/", "the engine"),
    ("inbox/", "the message endpoints"),
    ("questions/", "the Decisions page"),
)


def recipe_editable(rel: str) -> str:
    """"" when this relative path may be written through the file endpoint, else the owner
    that holds it. An entry ending in "/" claims its whole subtree; any other entry names
    exactly one file.
    """
    norm = str(rel).strip().replace("\\", "/").removeprefix("./").lstrip("/")
    for name, owner in NOT_EDITABLE_HERE:
        subtree = name.endswith("/")
        if norm == name.rstrip("/") or (subtree and norm.startswith(name)):
            return owner
    return ""


@router.put("/routines/{slug}/file")
def put_routine_file(request: Request, slug: str, body: RoutineFileBody) -> dict:
    """Edit one of the routine's RECIPE files — main.md, a stage module, a script, a note.
    A routine owns its recipe (materialized in), so those ARE editable here. This is the
    USER editing via the web (queued while a run is active) — distinct from a run, which may
    never write its own recipe or config.

    Its config and the engine-owned state are NOT editable here (`NOT_EDITABLE_HERE`): each
    has a validated endpoint of its own, and this one has no validation to offer.
    """
    info = _info(request, slug)
    # validate the path up front so a bad path is a 400 NOW, not a silent replay failure
    try:
        resolve_rel(info.cfg.dir, body.path)
    except PermissionError as exc:
        raise HTTPException(400, str(exc)) from exc
    if owner := recipe_editable(body.path):
        raise HTTPException(400, f"{body.path} is not editable here — it belongs to {owner}")
    payload = {"path": body.path, "content": body.content}

    def _apply() -> dict:
        # the applier a queued edit is replayed by, so the two cannot land differently
        return {"ok": True, **pending_edits.apply_file(
            info.cfg.dir, payload, request.app.state.server.routines_home, queued=False)}

    # D78-A: queue while a run is active (apply at run end) instead of a 409 busy toast
    return queue_or_apply(request, info, "file", payload, _apply)
