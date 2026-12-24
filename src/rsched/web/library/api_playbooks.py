"""Playbook library API: list (catalog), read MAIN.md + its on-demand detail files, lint-gated
MAIN edits, delete. The catalog carries each playbook's PROPOSED setup (playbook_setup) — read
for confirmation at creation; proposing applies nothing.
Playbooks are captured from conversations (Save/Update-playbook — see
api_conversations.py) and reused to seed new ones; here they are browsed and hand-edited like any
library doc. Git lives at the library root: `libgit` reads the log and
writes the commits.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from rsched.core.ids import is_slug
from rsched.git import libgit
from rsched.library import playbook_setup, playbooks, reads
from rsched.library.repo import head_commit
from rsched.lint.documents import lint_playbook_text
from rsched.lint.reads import library_problems

router = APIRouter(tags=["playbooks"])


def _home(request: Request):
    home = request.app.state.server.libraries_home
    if not home.is_dir():
        raise HTTPException(503, f"library not found at {home} — the daemon seeds it at boot")
    return home


def _slug(slug: str) -> str:
    """The playbook a URL segment names — or a 404 when it cannot name one.

    The slug is joined onto `playbooks/`, so a segment the slug alphabet does not allow is a
    PATH: `..` is the library root and `.` the playbooks dir itself, and DELETE rmtree'd
    whichever it was handed. Every playbook is created under `ids.slugify`, so a slug that
    fails `is_slug` names nothing that exists.
    """
    if not is_slug(slug):
        raise HTTPException(404, f"no playbook {slug!r}")
    return slug


@router.get("/playbooks")
def list_playbooks(request: Request) -> dict:
    """The catalog — feeds the new-conversation playbook picker AND the Library tab.

    `problems` comes off the SAME whole-library lint `/api/library` reports from
    (`lint.reads`, memoized on the library tree), not a second per-request pass over
    the same files: two lint paths over one document is how the composer's picker and the
    Library tab come to disagree about whether a playbook is clean.
    """
    home = _home(request)
    lint = library_problems(home)
    server = request.app.state.server
    # D313: each entry carries the SETUP its playbook proposes, sanitized here (the one place
    # that knows which rules and permissions the library actually holds) and credential-free by
    # construction — `connections` is provider NAMES, never an account. The picker renders it
    # for confirmation and the Library tab shows it; neither applies anything, and a confirmed
    # value travels the ordinary create form through the ordinary validators.
    known = {"rules": reads.doc_slugs(server.rules_home),
             "permissions": reads.doc_slugs(server.permissions_home)}
    items = [{**it, "problems": lint.get(f"playbooks/{it['slug']}/MAIN.md", []),
              "setup": playbook_setup.proposal(it, **known)}
             for it in playbooks.list_playbooks(home)]
    return {"playbooks": items, "head": head_commit(home)}


@router.get("/playbooks/{slug}")
def playbook_detail(request: Request, slug: str) -> dict:
    home = _home(request)
    pb = playbooks.read_playbook(home, _slug(slug))
    if pb is None:
        raise HTTPException(404, f"no playbook {slug!r}")
    return {"slug": slug, "content": pb["content"], "details": sorted(pb["details"]),
            "log": libgit.git_log(home, f"playbooks/{slug}")}


@router.get("/playbooks/{slug}/detail/{name}")
def playbook_detail_file(request: Request, slug: str, name: str) -> dict:
    body = playbooks.read_detail(_home(request), _slug(slug), name)
    if body is None:
        raise HTTPException(404, f"no detail file {name!r} in playbook {slug!r}")
    return {"slug": slug, "name": name, "content": body}


class PlaybookBody(BaseModel):
    content: str


@router.put("/playbooks/{slug}")
def put_playbook(request: Request, slug: str, body: PlaybookBody) -> dict:
    """Edit a playbook's MAIN.md (lint-gated, committed). Detail files are left untouched — they
    are managed by the Update-playbook distillation, not hand-edited here.
    """
    home = _home(request)
    if playbooks.read_playbook(home, _slug(slug)) is None:
        raise HTTPException(404, f"no playbook {slug!r}")
    problems = lint_playbook_text(body.content, filename=f"{slug}/MAIN.md")
    if problems:
        raise HTTPException(422, "; ".join(problems))
    playbooks.write_playbook(home, slug, main=body.content)
    libgit.commit(home, f"edit playbook {slug} via web", paths=[f"playbooks/{slug}"],
                  routines_home=request.app.state.server.routines_home)
    return {"ok": True, "head": head_commit(home)}


@router.delete("/playbooks/{slug}")
def delete_playbook(request: Request, slug: str) -> dict:
    home = _home(request)
    if not playbooks.delete_playbook(home, _slug(slug)):
        raise HTTPException(404, f"no playbook {slug!r}")
    libgit.commit(home, f"delete playbook {slug} via web", paths=[f"playbooks/{slug}"],
                  routines_home=request.app.state.server.routines_home)
    return {"ok": True, "head": head_commit(home)}
