"""Distilling a conversation into a library playbook: a NEW one, or a revision of the one the
conversation was seeded from. Either way the playbook is committed to the library.

The routes are plain `def`s, so the blocking model call runs in a worker thread.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from rsched.authoring import playbook_distill
from rsched.config import ServerConfig
from rsched.git import libgit
from rsched.library import playbook_setup, playbooks
from rsched.runs.registry import RoutineInfo
from rsched.web.routines.lookup import conversation_info

router = APIRouter(tags=["conversations"])


@router.post("/conversations/{slug}/playbook")
def save_playbook(request: Request, slug: str) -> dict:
    """Distil this conversation — its intent and the procedure that satisfied it — into a new
    playbook, its slug suffixed on a collision. 502 when the model gives no usable one.
    """
    info = conversation_info(request, slug)
    server = request.app.state.server
    try:
        pb = playbook_distill.distill_playbook(server, info.cfg.dir)
    except Exception as exc:
        raise HTTPException(502, f"could not distil a playbook: {exc}") from exc
    pb["slug"] = playbooks.unique_slug(server.libraries_home, pb["slug"])
    _commit(server, info, pb["slug"], pb, verb="save")
    return {"ok": True, "slug": pb["slug"], "title": pb["title"], "when": pb["when"],
            "axis": pb["axis"]}


@router.put("/conversations/{slug}/playbook")
def update_playbook(request: Request, slug: str) -> dict:
    """Revise the playbook this conversation was seeded from with what the person changed along
    the way. 400 when it was seeded from none, 404 when that playbook is gone.
    """
    info = conversation_info(request, slug)
    server = request.app.state.server
    bound = info.cfg.playbook_slug
    if not bound:
        raise HTTPException(400, "this conversation was not created from a playbook")
    existing = playbooks.read_playbook(server.libraries_home, bound)
    if existing is None:
        raise HTTPException(
            404, f"playbook {bound!r} no longer exists — use Save as playbook instead")
    try:
        pb = playbook_distill.revise_playbook(server, info.cfg.dir, existing["content"], bound)
    except Exception as exc:
        raise HTTPException(502, f"could not revise the playbook: {exc}") from exc
    _commit(server, info, bound, pb, verb="update")
    return {"ok": True, "slug": bound, "title": pb["title"], "axis": pb["axis"]}


def _commit(server: ServerConfig, info: RoutineInfo, playbook: str, pb: dict, *,
            verb: str) -> None:
    """Write the distilled `pb` as `playbooks/<playbook>` and commit it. The settings this
    conversation ran with travel along as the playbook's proposed setup, free of credentials.
    """
    home = server.libraries_home
    main_text, details = playbook_distill.materialize(
        pb, setup=playbook_setup.from_config(info.cfg))
    playbooks.write_playbook(home, playbook, main=main_text, details=details)
    libgit.commit(home, f"{verb} playbook {playbook} (from conversation {info.slug})",
                  routines_home=server.routines_home, paths=[f"playbooks/{playbook}"])
