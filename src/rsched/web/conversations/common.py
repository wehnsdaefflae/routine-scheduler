"""What the conversation routers share: the list row, starting a first reply, and the two answers
several of them give the same way — refusing while the daemon restarts, and saying whether a live
reply was told about a config edit.
"""

from __future__ import annotations

from fastapi import HTTPException, Request

from rsched.config import RoutineConfig
from rsched.core.ids import parse_run_id
from rsched.permissions.admin import ADMIN_HEADER, admin_token_valid, write_admin_marker
from rsched.runs import registry
from rsched.web.routines.live_signal import signal_config_change


def parent_slug(info: registry.RoutineInfo) -> str:
    """The slug this conversation was forked from; "" when it is nobody's branch."""
    return str((info.cfg.parent or {}).get("slug") or "")


def list_row(info: registry.RoutineInfo) -> dict:
    """One conversation as a list row. It names its `parent` because the list is the one read
    every conversation view makes: a view derives its whole branch family from the rows, and
    asks the `/lineage` route only when there is one.
    """
    last = info.last_run
    return {
        "slug": info.slug,
        "parent": parent_slug(info),
        "title": info.cfg.name,
        "tags": info.cfg.tags,
        "state": last.state if last else "new",
        "updated": (last.updated or last.ts) if last else "",
        "snippet": last.summary.splitlines()[0][:160] if last and last.summary else "",
        "run_id": last.run_id if last else None,
        "turns": last.turn if last else 0,
        "usage": last.usage if last else {},
        "question": bool(last and last.question),
    }


def refuse_while_draining(request: Request, detail: str) -> None:
    """503 while the daemon drains for a restart. A route that has to WAKE a conversation asks
    this before it writes anything: the wake would be refused and nothing re-drives an inbox
    after the restart, so whatever was written would be stranded and the retry would double it.
    """
    if request.app.state.runner.draining:
        raise HTTPException(503, detail)


async def fire_first_reply(request: Request, cfg: RoutineConfig) -> str | None:
    """Start a conversation's FIRST run and return its id, or None when the runner refuses. A
    valid admin token on the request makes that reply an admin leg.
    """
    admin = admin_token_valid(request.headers.get(ADMIN_HEADER))
    rid = await request.app.state.runner.fire(cfg, reason="conversation")
    if rid and admin:
        # No await since the fire returned, so the marker lands before the runner's supervisor
        # task spawns the engine that reads it.
        write_admin_marker(cfg.dir / "runs" / parse_run_id(rid)[1])
    return rid


def told_live_run(info: registry.RoutineInfo, fields: list[str], values: dict) -> dict:
    """Tell a reply in flight what changed; `{"told_live_run": True}` when there is one, else
    `{}` — merged into the answer of every config edit.
    """
    return {"told_live_run": True} if signal_config_change(info, fields, values) else {}
