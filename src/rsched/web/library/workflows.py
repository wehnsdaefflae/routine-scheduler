"""Workflow patterns: read one with its history, save one lint-gated, delete one.

Every write is committed. A routine owns the recipe it was materialized with, so no edit or
delete here reaches an existing one.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from rsched.core.paths import atomic_write
from rsched.git import libgit
from rsched.library import reads
from rsched.library.repo import head_commit, workflows_dir
from rsched.lint.workflows import lint_workflow_py
from rsched.runs.conversations import CONVERSE_WORKFLOW
from rsched.web.routines.lookup import server_of

from .lookup import library_home

router = APIRouter(tags=["workflows"])


class WorkflowBody(BaseModel):
    content: str


def _workflow_file(home: Path, slug: str) -> Path:
    """The file holding the workflow `slug`, or a 404."""
    path = workflows_dir(home) / f"{slug}.py"
    if not path.exists():
        raise HTTPException(404, f"no workflow {slug!r}")
    return path


@router.get("/workflows/{slug}")
def workflow_detail(request: Request, slug: str) -> dict:
    home = library_home(request)
    path = _workflow_file(home, slug)
    return {"slug": slug, "content": path.read_text(encoding="utf-8"),
            "log": libgit.git_log(home, str(path.relative_to(home)))}


@router.put("/workflows/{slug}")
def put_workflow(request: Request, slug: str, body: WorkflowBody) -> dict:
    home = library_home(request)
    server = server_of(request)
    problems = lint_workflow_py(body.content, filename=f"{slug}.py",
                                rule_slugs=reads.doc_slugs(server.rules_home))
    if problems:
        raise HTTPException(422, "; ".join(problems))
    rel = f"workflows/{slug}.py"
    atomic_write(home / rel, body.content.rstrip() + "\n")
    libgit.commit(home, f"edit {rel} via web", routines_home=server.routines_home,
                  paths=[rel])
    return {"ok": True, "head": head_commit(home)}


@router.delete("/workflows/{slug}")
def delete_workflow(request: Request, slug: str) -> dict:
    """Delete a pattern. `converse` is refused: every new conversation is materialized from it by
    slug, so without it none could be created.
    """
    if slug == CONVERSE_WORKFLOW:
        raise HTTPException(400, f"{CONVERSE_WORKFLOW} cannot be deleted — every conversation "
                                 "is materialized from it by slug")
    home = library_home(request)
    _workflow_file(home, slug).unlink()
    rel = f"workflows/{slug}.py"
    libgit.commit(home, f"delete {rel} via web", paths=[rel],
                  routines_home=server_of(request).routines_home)
    return {"ok": True, "head": head_commit(home)}
