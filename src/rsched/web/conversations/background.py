"""A conversation's detached background tasks: list, launch, cancel, and the teardown when the
conversation is deleted.

The daemon's `DetachedManager` (`daemon/background/detached.py`) owns a task's lifecycle. This
router reads `background_home` and starts a task only by leaving a request file for the
manager's next tick, exactly as the engine's `detach` action does.
"""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request

from rsched.core.ids import background_task_id
from rsched.core.paths import atomic_write_json, read_json
from rsched.runs import handback, registry
from rsched.web.routines.lookup import conversation_info
from rsched.web.runs.abort import abort_with_fallback

router = APIRouter(tags=["background"])


def _owns(owner: object, slug: str) -> bool:
    return isinstance(owner, dict) and owner.get("slug") == slug


def _tasks(request: Request, slug: str) -> dict[str, registry.RoutineInfo]:
    """Every task of this conversation that has a dir, by task id."""
    server = request.app.state.server
    return {taskid: task for taskid, task in registry.scan(server, server.background_home).items()
            if _owns(task.cfg.owner, slug)}


def _requests_dir(request: Request) -> Path:
    return request.app.state.server.background_home / ".requests"


def _requests(request: Request, slug: str) -> dict[str, tuple[Path, dict]]:
    """This conversation's request files the manager has not taken up yet, by task id."""
    found: dict[str, tuple[Path, dict]] = {}
    for path in sorted(_requests_dir(request).glob("*.json")):
        req = read_json(path)
        if isinstance(req, dict) and _owns(req.get("owner"), slug):
            found[str(req.get("taskid") or path.stem)] = (path, req)
    return found


def _landed_files(owner_dir: Path, taskid: str) -> list[str]:
    """The task's delivered files, as paths relative to the conversation dir — how the page's
    artifacts panel addresses them.
    """
    rel = handback.dirname(handback.BACKGROUND, taskid)
    base = owner_dir / rel
    if not base.is_dir():
        return []
    return sorted(f"{rel}/{p.relative_to(base).as_posix()}"
                  for p in base.rglob("*") if p.is_file())


def _task_row(taskid: str, task: registry.RoutineInfo) -> dict:
    last = task.last_run
    delivered = (task.cfg.dir / "delivered.json").exists()
    owner_dir = Path((task.cfg.owner or {}).get("dir") or "")
    return {"taskid": taskid, "label": task.cfg.name or taskid,
            "state": last.state if last else "pending",
            "run_id": last.run_id if last else "",
            "summary": last.summary[:200] if last else "",
            "started": last.ts if last else "",
            "delivered": delivered,
            "files": _landed_files(owner_dir, taskid) if delivered else []}


def _queued_row(taskid: str, req: dict) -> dict:
    return {"taskid": taskid, "label": str(req.get("label") or taskid), "state": "queued",
            "run_id": "", "summary": "", "started": "", "delivered": False, "files": []}


def background_rows(request: Request, slug: str) -> list[dict]:
    """One row per task, oldest first. A request not taken up yet is a row too, `queued` and
    last, so a task just launched shows at once.
    """
    rows = [_task_row(taskid, task) for taskid, task in _tasks(request, slug).items()]
    rows.sort(key=lambda row: row["run_id"])
    return rows + [_queued_row(taskid, req)
                   for taskid, (_, req) in _requests(request, slug).items()]


@router.get("/conversations/{slug}/background")
def list_background(request: Request, slug: str) -> list[dict]:
    """The background tasks this conversation launched."""
    conversation_info(request, slug)   # 404 if the conversation is gone
    return background_rows(request, slug)


@router.post("/conversations/{slug}/background")
def launch_background(request: Request, slug: str, prompt: Annotated[str, Form()],
                      workflow: Annotated[str, Form()] = "",
                      label: Annotated[str, Form()] = "") -> dict:
    """Ask for a background task: a person's own `detach`."""
    info = conversation_info(request, slug)
    if not prompt.strip():
        raise HTTPException(400, "empty prompt")
    taskid = background_task_id(slug)
    requests_dir = _requests_dir(request)
    requests_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(requests_dir / f"{taskid}.json",
                      {"taskid": taskid, "prompt": prompt.strip(),
                       "workflow": workflow.strip() or "general-task",
                       "label": label.strip() or "background task",
                       "owner": {"slug": slug, "dir": str(info.cfg.dir)}})
    return {"ok": True, "taskid": taskid}


async def _abort(request: Request, task: registry.RoutineInfo, reason: str) -> bool:
    """Stop the task's run, also one that outlived a daemon restart; True when a process was
    told to stop. `reason` is what the run's own abort record will say.
    """
    last = task.last_run
    if last is None:
        return False   # no run yet, so nothing to stop
    return await abort_with_fallback(request.app.state.runner, last.run_id, last.dir, reason)


@router.post("/conversations/{slug}/background/{taskid}/cancel")
async def cancel_background(request: Request, slug: str, taskid: str) -> dict:
    """Stop one of this conversation's tasks, or withdraw a request the manager has not taken up
    yet. 409 when nothing was stopped, so the page never claims a cancel that did not happen.
    """
    server = request.app.state.server
    task = registry.info(server, server.background_home, taskid)
    if task is None:
        queued = _requests(request, slug).get(taskid)
        # a dir without a config is a task the manager is making right now: too late to withdraw
        if queued and not (server.background_home / taskid).exists():
            queued[0].unlink(missing_ok=True)
            return {"ok": True, "cancelled": True}
    if task is None or not _owns(task.cfg.owner, slug):
        raise HTTPException(404, f"no background task {taskid!r} for conversation {slug!r}")
    if not await _abort(request, task, "a background task was cancelled"):
        raise HTTPException(409, "no live process for this task — it may already be done")
    return {"ok": True, "cancelled": True}


async def teardown_background(request: Request, slug: str) -> None:
    """Abort and remove every task of a conversation being deleted. A request not taken up yet
    needs nothing: the manager drops one whose owner is gone.
    """
    for task in _tasks(request, slug).values():
        await _abort(request, task, f"the owning conversation {slug!r} was deleted")
        await asyncio.to_thread(shutil.rmtree, task.cfg.dir, ignore_errors=True)
