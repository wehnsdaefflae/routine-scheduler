"""Detached background tasks of a conversation (the `detach` action): list, launch,
cancel, and the delete-time teardown. Split out of api_conversations — the routes stay
under /conversations/{slug}/background, so the UI contract is unchanged; the daemon's
DetachedManager (daemon/background/detached.py) owns the lifecycle, this router only reads
background_home and drops intents into its `.requests/`.
"""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request

from rsched.core.ids import background_task_id
from rsched.core.paths import atomic_write_json, read_json
from rsched.engine.children import child
from rsched.runs import registry

router = APIRouter(tags=["background"])


def _background_tasks(request: Request, owner_slug: str) -> list[tuple[str, registry.RoutineInfo]]:
    """(taskid, info) for every detached task owned by this conversation."""
    server = request.app.state.server
    catalog = registry.scan(server, server.background_home)
    return [(tid, ti) for tid, ti in catalog.items()
            if (ti.cfg.owner or {}).get("slug") == owner_slug]


def _landed_files(owner_dir: Path, taskid: str) -> list[str]:
    """The task's delivered artefacts, as paths the owner's artifact panel addresses.

    Same convention the delivery copied them under (`engine/child.handback_dirname`), read
    rather than re-spelled — the rail links each one into the panel, which keys on a path
    relative to the conversation dir.
    """
    rel = child.handback_dirname(child.BACKGROUND, taskid)
    base = owner_dir / rel
    if not base.is_dir():
        return []
    return sorted(f"{rel}/{p.relative_to(base).as_posix()}"
                  for p in base.rglob("*") if p.is_file())


def _pending_rows(request: Request, slug: str) -> list[dict]:
    """The tasks this conversation has ASKED for whose dir the DetachedManager has not made
    yet — one `.requests/<taskid>.json` each.

    Without them a task started from the composer is invisible until the next 5 s tick, so the
    control that claims "it appears in the rail at once" would be telling the truth only on
    average. A request file IS the task: intake is keyed on it, and it survives a restart.
    """
    reqs = request.app.state.server.background_home / ".requests"
    out: list[dict] = []
    for path in sorted(reqs.glob("*.json")):
        req = read_json(path)
        if not isinstance(req, dict) or (req.get("owner") or {}).get("slug") != slug:
            continue
        taskid = str(req.get("taskid") or path.stem)
        out.append({"taskid": taskid, "label": str(req.get("label") or taskid),
                    "state": "queued", "run_id": "", "summary": "", "started": "",
                    "delivered": False, "files": []})
    return out


def list_background_rows(request: Request, slug: str) -> list[dict]:
    out: list[dict] = []
    for taskid, ti in _background_tasks(request, slug):
        last = ti.last_run
        owner_dir = Path((ti.cfg.owner or {}).get("dir") or "")
        delivered = (ti.cfg.dir / "delivered.json").exists()
        out.append({"taskid": taskid, "label": ti.cfg.name or taskid,
                    "state": last.state if last else "pending",
                    "run_id": last.run_id if last else "",
                    "summary": (last.summary[:200] if last else ""),
                    # the run's own ts, which is what the rail counts elapsed time from
                    "started": last.ts if last else "",
                    "delivered": delivered,
                    "files": _landed_files(owner_dir, taskid) if delivered else []})
    out.sort(key=lambda r: r["run_id"])
    # the ones with no dir yet are the NEWEST, so they read last
    return out + _pending_rows(request, slug)


@router.get("/conversations/{slug}/background")
def list_background(request: Request, slug: str) -> list[dict]:
    """The detached tasks this conversation launched — for the run-view rail and monitoring."""
    from .conversations_common import conversation_info

    conversation_info(request, slug)   # 404 if the conversation is gone
    return list_background_rows(request, slug)


@router.post("/conversations/{slug}/background")
def launch_background(request: Request, slug: str, prompt: Annotated[str, Form()],
                      workflow: Annotated[str, Form()] = "",
                      label: Annotated[str, Form()] = "") -> dict:
    """Drop a detached-task intent for the DetachedManager to pick up next tick. Mirrors what
    the engine `detach` action does — exposed so a human (or a test) can launch one directly.
    """
    from .conversations_common import conversation_info

    info = conversation_info(request, slug)
    if not prompt.strip():
        raise HTTPException(400, "empty prompt")
    server = request.app.state.server
    taskid = background_task_id(slug)
    reqs = server.background_home / ".requests"
    reqs.mkdir(parents=True, exist_ok=True)
    atomic_write_json(reqs / f"{taskid}.json",
                      {"taskid": taskid, "prompt": prompt.strip(),
                       "workflow": (workflow.strip() or "general-task"),
                       "label": (label.strip() or "background task"),
                       "owner": {"slug": slug, "dir": str(info.cfg.dir)}})
    return {"ok": True, "taskid": taskid}


async def _abort(request: Request, ti: registry.RoutineInfo,
                 reason: str = "a background task was cancelled") -> bool:
    """Abort one detached task through the run abort path, falling back to its recorded pid
    when it outlived a daemon restart (no longer in the runner's active set). True when a
    process was told to stop.

    `reason` is what the task's own abort record will say it was stopped by (F751) — the two
    callers are different acts: a person cancelling one task, and a conversation being deleted
    out from under all of them.
    """
    from rsched.web.runs.api_run_control import abort_with_fallback

    last = ti.last_run
    if last is None:
        # D247: the runner aborts by RUN ID — a task with no run yet has no id to name, and
        # nothing of it is running either, so there is nothing to abort.
        return False
    return await abort_with_fallback(request.app.state.runner, last.run_id, last.dir, reason)


@router.post("/conversations/{slug}/background/{taskid}/cancel")
async def cancel_background(request: Request, slug: str, taskid: str) -> dict:
    """Abort a running detached task this conversation owns."""
    server = request.app.state.server
    ti = registry.info(server, server.background_home, taskid)
    if ti is None or (ti.cfg.owner or {}).get("slug") != slug:
        raise HTTPException(404, f"no background task {taskid!r} for conversation {slug!r}")
    if not await _abort(request, ti):
        # honesty: the UI used to toast "cancelling…" off ok:true while nothing died
        raise HTTPException(409, "no live process for this task — it may already be done")
    return {"ok": True, "cancelled": True}


async def teardown_background(request: Request, slug: str) -> None:
    """On conversation delete: abort + remove its detached tasks."""
    for _taskid, ti in _background_tasks(request, slug):
        await _abort(request, ti, f"the owning conversation {slug!r} was deleted")
        await asyncio.to_thread(shutil.rmtree, ti.cfg.dir, ignore_errors=True)
