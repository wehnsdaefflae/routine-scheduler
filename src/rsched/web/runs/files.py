"""The files a run read and wrote: the card that lists them, and the route that serves one.

Both resolve a path through `web/files/servable.py`, so the card offers a click exactly where
the route honours it.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from rsched.runs.fileactivity import file_activity
from rsched.web.files import servable
from rsched.web.files.card import files_card
from rsched.web.files.containment import file_response, open_within

from .lookup import find_run, owner_dir

router = APIRouter(tags=["runs"])


@router.get("/runs/{run_id}/files")
def run_files(request: Request, run_id: str) -> dict:
    """The paths the run touched, each with its counts and `servable`, and its compaction
    archives. `servable` is None for a row on a network share that no job has checked yet;
    `pending` says a job is on it, so the card asks again.
    """
    _, run_dir = find_run(request, run_id)
    state = request.app.state
    rows, pending = files_card(file_activity(run_dir), run_dir, server=state.server,
                               checks=state.file_checks, kept=state.file_verdicts)
    hist = run_dir / "history"
    history = (sorted(p.name for p in hist.iterdir() if p.is_file())
               if hist.is_dir() else [])
    return {"files": rows, "history": history, "pending": pending}


@router.get("/runs/{run_id}/file")
def run_file(request: Request, run_id: str, path: str) -> FileResponse:
    """Serve one file raw, never cached: from the run, its owning directory or a root the routine
    may read now. Its containment is proven on the file as opened, since a run's util can
    rearrange these directories while the console looks.
    """
    _, run_dir = find_run(request, run_id)
    roots = servable.roots_for_run(request.app.state.server, run_dir, owner_dir(run_dir))
    absolute = Path(path).is_absolute()
    bases = [] if absolute else next((row.get("bases") or [] for row in file_activity(run_dir)
                                      if row.get("path") == path), [])
    for resolved in servable.candidates(path, run_dir, roots, bases):
        try:
            fd = open_within(resolved, roots)
        except OSError:                # gone, not a regular file, or moved out from under us
            continue
        return file_response(fd, resolved.name, default_media="text/plain")
    where = "the run, its routine directory and the routine's granted read roots"
    if absolute:
        raise HTTPException(400, f"only files under {where} are served — {path!r} is "
                                 "outside all of them")
    raise HTTPException(404, f"no file {path!r} under {where}")
