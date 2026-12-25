"""A conversation's `grants:` mapping, one row at a time: the denials it carries (false rows),
the allow-forever grants it holds (true rows), and its exposure to the shared secret store.

Every write changes ONE named row and never replaces the mapping: this panel writes on click
with no draft to re-read first, so a replace would drop a row a Decisions click wrote in
between. No row means UNDECIDED — the engine asks on first use — and that is all a clear can
reach; each clear is locked to one sign, so neither can do the other's job.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from rsched.core.paths import atomic_write_yaml, read_yaml
from rsched.permissions.entities import parse_entity
from rsched.runs.registry import RoutineInfo
from rsched.web.routines.lookup import conversation_info

from .common import told_live_run

router = APIRouter(tags=["conversation-config"])

#: The one entity class the exposure dial reaches.
_CLASS_PREFIX = "secret:"


class ClearBody(BaseModel):
    """The row to clear, by entity id."""

    model_config = ConfigDict(extra="forbid")

    entity: str


class ExposureBody(BaseModel):
    """One shared-store secret's exposure: true exposes, false withholds, null is undecided.
    `name` is a STORE name and the entity id is built from it, which locks the write to
    `secret:` rows.
    """

    model_config = ConfigDict(extra="forbid")

    name: str
    expose: bool | None = None


# ---- the mapping on disk --------------------------------------------------------------------


def _grants_in(raw: object) -> dict:
    grants = raw.get("grants") if isinstance(raw, dict) else None
    return dict(grants) if isinstance(grants, dict) else {}


def _stored_grants(conv_dir: Path) -> dict:
    """The mapping as `routine.yaml` carries it, not as the loader reads it: a row the loader
    would drop is still in the file, and a row the operator can see must be one they can clear.
    """
    return _grants_in(read_yaml(conv_dir / "routine.yaml", {}))


def _rows(conv_dir: Path, sign: bool) -> list[str]:
    """The entity ids of every row of this sign, whatever its class, sorted."""
    return sorted(k for k, v in _stored_grants(conv_dir).items() if v is sign)


def _exposure(conv_dir: Path) -> dict[str, bool]:
    """`{NAME: exposed}` for the `secret:` rows. The store's own names are not listed: they are
    the settings endpoint's, which the routine token may not read.
    """
    return {k.removeprefix(_CLASS_PREFIX): v for k, v in _stored_grants(conv_dir).items()
            if k.startswith(_CLASS_PREFIX) and isinstance(v, bool)}


def _edit(info: RoutineInfo, change: Callable[[dict], None]) -> dict:
    """Apply `change` to the mapping and save it, telling a reply in flight (`told_live_run`)."""
    path = info.cfg.dir / "routine.yaml"
    raw = read_yaml(path, {})
    if not isinstance(raw, dict):
        raise HTTPException(500, f"{path}: expected a mapping at top level")
    grants = _grants_in(raw)
    change(grants)
    raw["grants"] = grants
    atomic_write_yaml(path, raw)
    return told_live_run(info, ["grants"], {"grants": grants})


# ---- clearing a row -------------------------------------------------------------------------


def _stored_key(grants: dict, entity: str, sign: bool) -> str | None:
    """The key of the row of this sign that `entity` names, as the file spells it: tried as
    sent, then in the canonical form a Decisions click writes. None when there is none.
    """
    parsed = parse_entity(entity)
    spellings = [entity, *([f"{parsed[0]}:{parsed[1]}"] if parsed else [])]
    return next((key for key in spellings if grants.get(key) is sign), None)


def _clear_row(info: RoutineInfo, entity: str, *, sign: bool) -> dict:
    """Delete one row of this sign; 404 when there is none, a row of the OTHER sign included."""
    cleared: list[str] = []

    def drop(grants: dict) -> None:
        # matched on the very mapping that is saved: a row re-decided meanwhile keeps its new sign
        key = _stored_key(grants, entity, sign)
        if key is None:
            kind = "held-grant" if sign else "declined-access"
            raise HTTPException(404, f"{info.slug} has no {kind} row for {entity!r}")
        del grants[key]
        cleared.append(key)

    told = _edit(info, drop)
    return {"ok": True, "cleared": cleared[0], **told}


@router.get("/conversations/{slug}/declined")
def list_declined(request: Request, slug: str) -> dict:
    """The denials: what this conversation no longer asks for."""
    info = conversation_info(request, slug)
    return {"slug": info.slug, "declined": _rows(info.cfg.dir, sign=False)}


@router.post("/conversations/{slug}/declined/clear")
def clear_declined(request: Request, slug: str, body: ClearBody) -> dict:
    """Lift one denial, so the entity can be requested again."""
    info = conversation_info(request, slug)
    out = _clear_row(info, body.entity.strip(), sign=False)
    return {**out, "declined": _rows(info.cfg.dir, sign=False)}


@router.get("/conversations/{slug}/grants")
def list_held(request: Request, slug: str) -> dict:
    """The allow-forever grants this conversation holds."""
    info = conversation_info(request, slug)
    return {"slug": info.slug, "held": _rows(info.cfg.dir, sign=True)}


@router.post("/conversations/{slug}/grants/clear")
def clear_held(request: Request, slug: str, body: ClearBody) -> dict:
    """Withdraw one allow-forever grant, so the entity is asked for on its next use."""
    info = conversation_info(request, slug)
    out = _clear_row(info, body.entity.strip(), sign=True)
    return {**out, "held": _rows(info.cfg.dir, sign=True)}


# ---- the shared store's exposure ------------------------------------------------------------


def _secret_entity(name: str) -> str:
    """The entity id of a valid shared-store name, or 400."""
    parsed = parse_entity(f"{_CLASS_PREFIX}{name}")
    if parsed is None:
        raise HTTPException(400, f"{name!r} is not a central-store secret name "
                                 f"(letters, digits and underscores, not starting with a digit)")
    return f"{parsed[0]}:{parsed[1]}"


@router.get("/conversations/{slug}/secret-exposure")
def read_exposure(request: Request, slug: str) -> dict:
    """Which shared-store secrets this conversation's util calls may receive; an absent name is
    undecided.
    """
    info = conversation_info(request, slug)
    return {"slug": info.slug, "exposure": _exposure(info.cfg.dir)}


@router.put("/conversations/{slug}/secret-exposure")
def set_exposure(request: Request, slug: str, body: ExposureBody) -> dict:
    """Decide one secret's exposure ahead of its first use, or return it to undecided. The row
    is the one a Decisions click writes, so the engine honours both alike.
    """
    info = conversation_info(request, slug)
    entity = _secret_entity(body.name.strip())

    def decide(grants: dict) -> None:
        if body.expose is None:
            grants.pop(entity, None)
        else:
            grants[entity] = body.expose

    told = _edit(info, decide)
    return {"ok": True, "entity": entity, "exposure": _exposure(info.cfg.dir), **told}
