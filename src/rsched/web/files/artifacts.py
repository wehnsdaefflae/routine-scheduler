"""A run's deliverables: listing, serving and deleting the files under the deliverable dirs of a
routine or a conversation, for the artifact panel both have.

One list of dirs governs all three, so a file the panel shows can always be opened and removed.
Which dirs those are, and what inside them is an intermediate, is the engine's own definition of
what a run produced: the panel and the run's deliverables card cannot disagree.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import FileResponse

from rsched.core.paths import resolve_rel, within
from rsched.engine.finish.deliverables import DELIVERABLE_DIRS, SKIP_SEGMENTS

from .containment import file_response, open_beneath, open_within

#: The dirs the panel lists, serves from and deletes in, under `base_dir`.
ARTIFACT_DIRS = DELIVERABLE_DIRS


def _is_deliverable(rel: Path) -> bool:
    """False for anything under an intermediates directory or a dot-dir."""
    return not any(part in SKIP_SEGMENTS or part.startswith(".") for part in rel.parts[1:])


def list_artifacts(base_dir: Path) -> list[dict]:
    """Every deliverable under `base_dir`, newest first. Each row's `path` is relative to
    `base_dir`, the form serving and deleting take.
    """
    out: list[dict] = []
    for sub in ARTIFACT_DIRS:
        art = base_dir / sub
        if not art.is_dir():
            continue
        for p in art.rglob("*"):
            rel = p.relative_to(base_dir)
            if not _is_deliverable(rel):
                continue
            try:
                st = p.stat()
            except OSError:              # gone since it was listed: a run is writing here
                continue
            if stat.S_ISREG(st.st_mode):
                out.append({"path": str(rel), "name": p.name,
                            "size": st.st_size, "mtime": int(st.st_mtime)})
    out.sort(key=lambda x: x["mtime"], reverse=True)
    return out


def _resolve_deliverable(base_dir: Path, path: str, subdirs: tuple[str, ...],
                         verb: str) -> Path:
    """Resolve a client-supplied path to one real file under `subdirs`, or raise.

    The one path-traversal guard, for deleting and serving alike. Containment is tested on the
    resolved path, since a lexical prefix test would wave `artifacts/../routine.yaml` through,
    and proven again on what is opened (`containment`). `verb` only completes the 400's wording.
    """
    try:
        p = resolve_rel(base_dir, path.lstrip("/"))
    except PermissionError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not any(within(base_dir / sub, p) for sub in subdirs):
        allowed = " and ".join(f"{s}/" for s in subdirs)
        raise HTTPException(400, f"only {allowed} files {verb}")
    if not p.is_file():
        raise HTTPException(404, f"no file {path!r}")
    return p


def delete_artifact(base_dir: Path, path: str) -> dict:
    """Delete one deliverable. Never wider than the deliverable dirs: a conversation's
    `attachments/` are the user's uploads, served but not removable, hence no `subdirs` here.

    The unlink is relative to the directory as opened and proven contained: through a path, a
    component swapped after the check would delete a same-named file wherever a util pointed it.
    """
    p = _resolve_deliverable(base_dir, path, ARTIFACT_DIRS, "can be deleted")
    changed = f"{path!r} changed while it was being deleted"
    try:
        dfd = open_beneath(p.parent, [base_dir / sub for sub in ARTIFACT_DIRS],
                           os.O_RDONLY | os.O_DIRECTORY)
    except OSError as exc:
        raise HTTPException(400, f"{changed}: {exc}") from exc
    try:
        os.unlink(p.name, dir_fd=dfd)
    except FileNotFoundError as exc:
        raise HTTPException(404, f"no file {path!r}") from exc
    except OSError as exc:
        raise HTTPException(400, f"{changed}: {exc}") from exc
    finally:
        os.close(dfd)
    return {"ok": True, "deleted": str(p.relative_to(base_dir))}


def serve_file(base_dir: Path, path: str,
               subdirs: tuple[str, ...] = ARTIFACT_DIRS) -> FileResponse:
    """Serve one file raw from `subdirs` only, never cached. `attachments/` is the one other dir
    a caller may name.
    """
    p = _resolve_deliverable(base_dir, path, subdirs, "are served")
    try:
        fd = open_within(p, [base_dir / sub for sub in subdirs])
    except FileNotFoundError as exc:
        raise HTTPException(404, f"no file {path!r}") from exc
    except OSError as exc:
        raise HTTPException(400, f"{path!r} changed while it was being served: {exc}") from exc
    return file_response(fd, p.name, default_media="application/octet-stream")
