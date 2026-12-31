"""A routine's settings page: every setting as ONE document, the pending changes proposed to it,
and the single accept that applies what the person kept (docs/patterns.md).

`accept` routes each field to the writer that already owns it — the validated PATCH path, the
trigger list, the finish line — so nothing is written two ways. The pattern library the page
reads a routine against is `patterns.py`.
"""

from __future__ import annotations

from fastapi import APIRouter, FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, ValidationError

from rsched.config import ServerConfig
from rsched.core.paths import read_yaml
from rsched.fleet import lanes
from rsched.runs import registry
from rsched.settings import drafts, fields, patterns, recommend
from rsched.settings.patch_merge import reconciled_triggers
from rsched.settings.patchmodels import RoutinePatch

from . import finishline, held_accepts
from .cards import lane_ref
from .config_write import write_routine_config
from .lookup import find_routine, routine_info, server_of
from .patch import apply_updates, patch_updates

router = APIRouter(tags=["settings"])

#: The fields a pattern-less routine offers to "Save as new pattern" by default: everything a
#: pattern may govern except the bindings that name THIS routine's resources.
DEFAULT_PATTERN_FIELDS = tuple(k for k in fields.GOVERNABLE if k not in (
    "schedule", "fs_read_roots", "fs_write_roots", "connections", "machines", "grants"))


def field_meta() -> list[dict]:
    """The field vocabulary every settings surface renders from, so no page keeps a second copy
    of the labels.
    """
    return [{"key": f.key, "group": f.group, "label": f.label, "shape": f.shape,
             "governable": f.governable, "ask_first": f.ask_first} for f in fields.FIELDS]


def lane_managed(server: ServerConfig, slug: str) -> dict | None:
    """The scheduled lane that fires this routine, as the pages name it, or None."""
    return lane_ref(lanes.scheduled_lane_by_member(server.routines_home).get(slug))


def payload(server: ServerConfig, slug: str) -> dict:
    """The settings page's document. Reading it drops pending changes the routine already holds."""
    cfg = find_routine(server, slug).cfg
    saved = fields.snapshot(cfg)
    pattern = patterns.read(server.libraries_home, cfg.pattern) if cfg.pattern else None
    draft = drafts.prune(server.routines_home, slug, saved, cfg.pattern)
    lane = lane_managed(server, slug)
    keys = sorted(pattern["settings"]) if pattern else list(DEFAULT_PATTERN_FIELDS)
    # A lane-managed routine's clock is the LANE's: its own schedule value decides nothing, so
    # it can neither depart from a pattern nor distinguish two of them.
    compared = [k for k in keys if not (lane and k == "schedule")]
    candidate = {k: saved[k] for k in compared}
    identical = [p["slug"] for p in patterns.list_all(server.libraries_home)
                 if sorted(p["settings"]) == keys
                 and fields.matches(candidate, {k: p["settings"][k] for k in compared})]
    overrides = (fields.overrides(saved, {k: v for k, v in pattern["settings"].items()
                                          if k in compared}) if pattern else [])
    return {
        "slug": slug,
        "fields": saved,
        "meta": field_meta(),
        "pattern": pattern,
        "pattern_missing": bool(cfg.pattern and pattern is None),
        "overrides": overrides,
        "draft": draft,
        # an accept pressed while a run was active, waiting for that run to end
        "held_accept": held_accepts.held(server, slug),
        # "Save as new pattern" is offered exactly when these values are no pattern yet
        "identical": identical,
        "save_as_enabled": not identical,
        "save_as_fields": keys,
        "lane_managed": lane,
        # this process understands `base` on the accept. static/ is served from disk and Python
        # is whatever the daemon booted with, so between a landing and the restart the console is
        # newer than the process: without this the new page would post a field the old model
        # forbids and every accept would 422 (F696).
        "accept_guards_base": True,
    }


@router.get("/routines/{slug}/settings")
def get_settings(request: Request, slug: str) -> dict:
    return payload(server_of(request), slug)


# -- the accept --------------------------------------------------------------------------------


class ApplyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    changes: dict = {}
    # the pattern to follow once these land: a slug, "" for none, absent to leave it as is
    pattern: str | None = None
    # what the fields held when the page the click came from was read; absent asserts nothing
    base: dict | None = None


def stale_base(saved: dict, base: dict | None) -> list[str]:
    """The fields of `base` the saved settings no longer hold — decided since the page was read.

    The accept applies absolute values, so a field moved under an open page would be overwritten
    by what that page still shows. `pending_accepts` states the rule for the held accept: an older
    click never overwrites a newer decision, and never half-applies. This is that rule at the
    immediate accept, which until now had nothing to compare against.
    """
    read_with = base or {}
    return sorted(k for k, was in read_with.items()
                  if k in fields.BY_KEY and not fields.equal(k, was, saved.get(k)))


def _patch_of(changes: dict, pattern: str | None, *, in_lane: bool) -> dict:
    """The routine.yaml part of an accept, in the PATCH route's shape: not yet judged."""
    patch = dict(fields.patch_shape(key, value, in_lane) for key, value in changes.items()
                 if key not in ("triggers", "finish_line"))
    if pattern is not None:
        patch["pattern"] = pattern
    return patch


def _checked_triggers(info: registry.RoutineInfo, target: object) -> list[dict]:
    current = read_yaml(info.cfg.dir / "routine.yaml", {}).get("triggers") or []
    return reconciled_triggers([t for t in current if isinstance(t, dict)], target)


def _checked_finish_line(doc: object) -> dict:
    """Through the PUT route's own model and checks, so both doors refuse the same documents."""
    try:
        body = finishline.FinishLineBody.model_validate(doc or {}).model_dump()
    except ValidationError as exc:
        raise HTTPException(422, f"finish_line: {exc}") from exc
    finishline.checked(body)
    return body


def accept(app: FastAPI, slug: str, body: ApplyBody) -> dict:
    """Apply every change the person kept, whole or not at all: the config fields, the triggers
    and the finish line are each checked before the first is written.

    A value the routine already holds is dropped, so an accept never commits noise. While a run is
    active the accept is refused and HELD; `drains` replays it through this function when the run
    ends, so held and immediate accepts land identically.
    """
    server: ServerConfig = app.state.server
    info = find_routine(server, slug)
    saved = fields.snapshot(info.cfg)
    if unknown := [k for k in body.changes if k not in fields.BY_KEY]:
        raise HTTPException(422, f"not a setting: {', '.join(unknown)}")
    if moved := stale_base(saved, body.base):
        labels = ", ".join(fields.BY_KEY[k].label for k in moved)
        raise HTTPException(409, f"{labels} changed since this page was read, so this accept "
                                 "would overwrite a newer decision. Nothing was written — "
                                 "reload the page and decide again.")
    wanted = {k: v for k, v in body.changes.items() if not fields.equal(k, saved.get(k), v)}
    pattern = body.pattern if body.pattern != info.cfg.pattern else None
    if wanted or pattern is not None:
        held_accepts.hold_or_refuse(app, info, changes=wanted, pattern=body.pattern,
                                    base={k: saved.get(k) for k in wanted})
    patch = _patch_of(wanted, pattern, in_lane=lane_managed(server, slug) is not None)
    try:
        updates = patch_updates(RoutinePatch.model_validate(patch))
    except ValidationError as exc:
        raise HTTPException(422, str(exc)) from exc
    triggers = _checked_triggers(info, wanted["triggers"]) if "triggers" in wanted else None
    finish = _checked_finish_line(wanted["finish_line"]) if "finish_line" in wanted else None
    applied: list[str] = []
    if updates:
        result = apply_updates(app, info, updates,
                               message=f"settings accepted via web ({', '.join(sorted(patch))})")
        applied += result["updated"]
    if triggers is not None:
        raw = read_yaml(info.cfg.dir / "routine.yaml", {})
        raw["triggers"] = triggers
        write_routine_config(app, info, raw, message="triggers set via web (settings)",
                             fields=["triggers"])
        applied.append("triggers")
    if finish is not None:
        finishline.save(server, info.cfg.dir, slug, info.cfg.name, finish)
        applied.append("finish_line")
    drafts.clear(server.routines_home, slug)
    return {"ok": True, "applied": applied, **payload(server, slug)}


@router.post("/routines/{slug}/settings")
def apply_settings(request: Request, slug: str, body: ApplyBody) -> dict:
    return accept(request.app, slug, body)


# -- pending changes: proposed here, written to the routine only by the accept -------------------


def _propose(server: ServerConfig, slug: str, *, changes: dict[str, dict], pattern: str | None,
             message: str, source: str) -> None:
    """Write pending changes. A value the accept would refuse is a 422 now, naming it, rather than
    a refusal later that takes the whole accept with it.
    """
    try:
        drafts.write(server.routines_home, slug, changes=changes, pattern=pattern,
                     message=message, source=source)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def _changes_to_follow(saved: dict, pattern: dict) -> dict[str, dict]:
    """The pending changes that give a routine every value `pattern` governs."""
    return {k: {"value": row["after"], "reason": f"the value {pattern['title']} carries"}
            for k, row in fields.diff(saved, pattern["settings"],
                                      list(pattern["settings"])).items()}


@router.delete("/routines/{slug}/settings/draft")
def discard_draft(request: Request, slug: str) -> dict:
    routine_info(request, slug)
    drafts.clear(server_of(request).routines_home, slug)
    return {"ok": True}


class FollowBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pattern: str


@router.post("/routines/{slug}/settings/follow")
def propose_pattern(request: Request, slug: str, body: FollowBody) -> dict:
    """Propose following another pattern: its governed values that differ from this routine's
    become pending changes.
    """
    info = routine_info(request, slug)
    server = server_of(request)
    pattern = patterns.read(server.libraries_home, body.pattern)
    if pattern is None:
        raise HTTPException(404, f"no settings pattern {body.pattern!r}")
    _propose(server, slug, changes=_changes_to_follow(fields.snapshot(info.cfg), pattern),
             pattern=pattern["slug"],
             message=f"these changes make it follow {pattern['title']}.", source="follow")
    return payload(server, slug)


@router.post("/routines/{slug}/settings/recommend")
def recommend_settings(request: Request, slug: str) -> dict:
    """"Recommend for this routine": the pattern that fits it now, and what it needs beyond that
    pattern, as pending changes. Slow: model calls over the routine's recipe.
    """
    cfg = routine_info(request, slug).cfg
    server = server_of(request)
    main = cfg.dir / "main.md"
    task = (cfg.description + "\n\n"
            + (main.read_text(encoding="utf-8") if main.is_file() else ""))
    current = patterns.read(server.libraries_home, cfg.pattern) if cfg.pattern else None
    workflow = (current or {}).get("workflow") or cfg.workflow_slug
    chosen = recommend.choose(server, workflow=workflow, name=cfg.name, task=task)
    pattern = patterns.read(server.libraries_home, chosen) if chosen else None
    saved = fields.snapshot(cfg)
    switch = None
    changes: dict[str, dict] = {}
    if pattern is not None and pattern["slug"] != cfg.pattern:
        switch = pattern["slug"]
        changes = _changes_to_follow(saved, pattern)
    base = {**saved, **{k: change["value"] for k, change in changes.items()}}
    changes.update(recommend.recommend(server, slug=slug, saved=base, pattern=pattern,
                                       context=task))
    if changes or switch:
        _propose(server, slug, changes=changes, pattern=switch,
                 message=recommend.CHECK_MESSAGE, source="recommend")
    return payload(server, slug)
