"""Playbooks: the catalog, one playbook's MAIN.md and its detail files, lint-gated MAIN edits,
delete.

Playbooks are captured from conversations and start new ones (`web/conversations`); here they
are browsed and hand-edited. The catalog carries the setup each one PROPOSES: a picker shows it
for confirmation, and nothing here applies it.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from rsched.core.ids import is_slug
from rsched.git import libgit
from rsched.library import playbook_setup, playbooks, reads
from rsched.library.repo import head_commit
from rsched.lint.documents import lint_playbook_text
from rsched.lint.reads import library_problems
from rsched.web.routines.lookup import server_of

from .lookup import library_home

router = APIRouter(tags=["playbooks"])


class PlaybookBody(BaseModel):
    content: str


class BookmarkBody(BaseModel):
    bookmarked: bool


def _home(request: Request) -> Path:
    return library_home(request, called="library")


def _slug(slug: str) -> str:
    """The playbook a URL segment names, or a 404 when it cannot name one. The slug becomes a
    directory under `playbooks/`, so `..` or `.` would hand DELETE the library itself.
    """
    if not is_slug(slug):
        raise HTTPException(404, f"no playbook {slug!r}")
    return slug


@router.get("/playbooks")
def list_playbooks(request: Request) -> dict:
    """The catalog behind the new-conversation picker and the Library tab.

    `problems` comes from the lint the Library tab reads too, so the two agree. `setup` is
    checked here against the rules and permissions the library actually holds, and names
    connection providers, never an account.
    """
    home = _home(request)
    lint = library_problems(home)
    server = server_of(request)
    rules = reads.doc_slugs(server.rules_home)
    permissions = reads.doc_slugs(server.permissions_home)
    items = [{**it, "problems": lint.get(f"playbooks/{it['slug']}/MAIN.md", []),
              "setup": playbook_setup.proposal(it, rules=rules, permissions=permissions)}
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


@router.put("/playbooks/{slug}")
def put_playbook(request: Request, slug: str, body: PlaybookBody) -> dict:
    """Edit an existing playbook's MAIN.md. Its detail files belong to the distillation that
    wrote them and are left alone.
    """
    home = _home(request)
    if playbooks.read_playbook(home, _slug(slug)) is None:
        raise HTTPException(404, f"no playbook {slug!r}")
    problems = lint_playbook_text(body.content, filename=f"{slug}/MAIN.md")
    if problems:
        raise HTTPException(422, "; ".join(problems))
    playbooks.write_playbook(home, slug, main=body.content)
    libgit.commit(home, f"edit playbook {slug} via web", paths=[f"playbooks/{slug}"],
                  routines_home=server_of(request).routines_home)
    return {"ok": True, "head": head_commit(home)}


@router.put("/playbooks/{slug}/bookmark")
def put_playbook_bookmark(request: Request, slug: str, body: BookmarkBody) -> dict:
    """Mark or unmark one playbook. The mark lives in its own MAIN.md, so it survives a restart
    and a different browser, and the catalog puts the marked ones first.

    Its own route rather than the MAIN edit above: marking is one click on a row, and routing it
    through a whole-document PUT would make a reader's click a chance to lose an edit.
    """
    home = _home(request)
    if not playbooks.set_bookmark(home, _slug(slug), marked=body.bookmarked):
        raise HTTPException(404, f"no playbook {slug!r}")
    verb = "bookmark" if body.bookmarked else "unbookmark"
    libgit.commit(home, f"{verb} playbook {slug} via web", paths=[f"playbooks/{slug}"],
                  routines_home=server_of(request).routines_home)
    return {"ok": True, "slug": slug, "bookmarked": body.bookmarked, "head": head_commit(home)}


@router.delete("/playbooks/{slug}")
def delete_playbook(request: Request, slug: str) -> dict:
    home = _home(request)
    if not playbooks.delete_playbook(home, _slug(slug)):
        raise HTTPException(404, f"no playbook {slug!r}")
    libgit.commit(home, f"delete playbook {slug} via web", paths=[f"playbooks/{slug}"],
                  routines_home=server_of(request).routines_home)
    return {"ok": True, "head": head_commit(home)}
