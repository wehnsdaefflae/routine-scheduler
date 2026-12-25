"""The library of settings patterns: listing them, saving a routine's values as a new one, and
deleting one.

A pattern is a reference, never a layer: its followers' values are their own, so nothing here
changes a setting — only which pattern a routine names.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from rsched.core.paths import read_yaml
from rsched.git import libgit
from rsched.library import patterns as pattern_files
from rsched.runs import registry
from rsched.settings import fields, patterns

from .config_write import write_routine_config
from .lookup import routine_info, server_of
from .patch import apply_updates
from .settings import field_meta, payload

router = APIRouter(tags=["settings"])


class SaveAsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str
    summary: str
    when: str = ""
    workflow: str = ""
    fields: list[str] | None = None


@router.post("/routines/{slug}/patterns")
def save_as_pattern(request: Request, slug: str, body: SaveAsBody) -> dict:
    """"Save as new pattern": this routine's values for the chosen fields become a pattern, which
    it follows from now on. Refused when a pattern already carries exactly these values.
    """
    info = routine_info(request, slug)
    server = server_of(request)
    saved = fields.snapshot(info.cfg)
    keys = [k for k in (body.fields or payload(server, slug)["save_as_fields"])
            if k in fields.BY_KEY and fields.BY_KEY[k].governable]
    settings = {k: saved[k] for k in keys}
    same = [p["slug"] for p in patterns.list_all(server.libraries_home)
            if sorted(p["settings"]) == sorted(keys) and fields.matches(settings, p["settings"])]
    if same:
        raise HTTPException(409, f"pattern {same[0]!r} already carries exactly these values — "
                                 "follow it instead of saving a copy")
    new_slug = pattern_files.unique_slug(server.libraries_home, body.title)
    workflow = body.workflow or (patterns.read(server.libraries_home, info.cfg.pattern) or {}).get(
        "workflow") or info.cfg.workflow_slug or "general-task"
    try:
        pattern = patterns.create(server.libraries_home, new_slug, {
            "title": body.title, "summary": body.summary, "when": body.when,
            "workflow": workflow, "settings": settings, "from_routine": slug})
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    libgit.commit(server.libraries_home, f"new settings pattern {new_slug} from {slug} via web",
                  routines_home=server.routines_home,
                  paths=[f"{pattern_files.SUBDIR}/{new_slug}.yaml"])
    apply_updates(request.app, info, {"pattern": new_slug},
                  message=f"follow new settings pattern {new_slug} via web")
    return {"ok": True, "pattern": pattern, **payload(server, slug)}


@router.get("/patterns")
def list_patterns(request: Request) -> dict:
    server = server_of(request)
    rows = patterns.list_all(server.libraries_home)
    for p in rows:
        p["followers"] = pattern_files.followers(server.routines_home, p["slug"])
    return {"patterns": rows, "meta": field_meta()}


@router.get("/patterns/{slug}")
def pattern_detail(request: Request, slug: str) -> dict:
    server = server_of(request)
    pattern = patterns.read(server.libraries_home, slug)
    if pattern is None:
        raise HTTPException(404, f"no settings pattern {slug!r}")
    return {**pattern, "followers": pattern_files.followers(server.routines_home, slug)}


@router.delete("/patterns/{slug}")
def delete_pattern(request: Request, slug: str) -> dict:
    """Delete a pattern, and stop its followers naming it in the same operation; they keep every
    value they hold. A file that no longer parses is deleted the same way: nothing else can.
    """
    server = server_of(request)
    if not pattern_files.exists(server.libraries_home, slug):
        raise HTTPException(404, f"no settings pattern {slug!r}")
    released = []
    for follower in pattern_files.followers(server.routines_home, slug):
        info = registry.info(server, server.routines_home, follower)
        if info is None:
            continue
        raw = read_yaml(info.cfg.dir / "routine.yaml", {})
        raw.pop("pattern", None)
        write_routine_config(request.app, info, raw,
                             message=f"settings pattern {slug} deleted — follows none now",
                             fields=["pattern"])
        released.append(follower)
    pattern_files.delete(server.libraries_home, slug)
    libgit.commit(server.libraries_home, f"delete settings pattern {slug} via web",
                  routines_home=server.routines_home, paths=[f"{pattern_files.SUBDIR}/{slug}.yaml"])
    return {"ok": True, "released": released}
