"""What the console's conversation pages read: the list, one conversation's detail, its phase
graph, scripts, artifacts and files — plus the two removals, of an artifact and of the whole
conversation.

Transcript, live tail and abort ride the `/api/runs` endpoints, whose run lookup spans the
homes. A conversation is unversioned, so deleting one is final.
"""

from __future__ import annotations

import asyncio
import shutil

from fastapi import APIRouter, HTTPException, Request

from rsched.config import ROUTINE_MODEL_ROLES
from rsched.config.base import DEFAULT_LADDER
from rsched.core.paths import read_yaml
from rsched.endpoints.window import window_meta
from rsched.engine.oversight.ladder import DEFAULT_TURN_INTERVAL, oversight_turns_for
from rsched.execution import scripts
from rsched.machines import privilege
from rsched.readmodels import playbook_offer
from rsched.runs import conversations as conv_mod
from rsched.runs import isolation, registry
from rsched.settings.config_fields import decision_picker, effort_picker
from rsched.web.files import artifacts
from rsched.web.machine import broker
from rsched.web.routines.authority import permission_layers_detail
from rsched.web.routines.busy import guard_not_active
from rsched.web.routines.lookup import conversation_info

from .background import background_rows, teardown_background
from .common import list_row

router = APIRouter(tags=["conversations"])


@router.get("/conversations")
def list_conversations(request: Request) -> list[dict]:
    """Every conversation's row, the most recently updated first."""
    server = request.app.state.server
    rows = [list_row(info) for info in registry.scan(server, server.conversations_home).values()]
    return sorted(rows, key=lambda row: row["updated"], reverse=True)


@router.get("/conversations/{slug}")
def detail(request: Request, slug: str) -> dict:
    """One conversation's page: its list row, its config with the pickers that edit it, its
    runs, goals and background tasks.
    """
    info = conversation_info(request, slug)
    cfg, last = info.cfg, info.last_run
    server = request.app.state.server
    # the root lists as the file spells them (`~` unexpanded): the page edits these strings
    raw = read_yaml(cfg.dir / "routine.yaml", {})
    instruction = cfg.dir / "instruction.md"
    permissions, capabilities = permission_layers_detail(
        server, cfg.permissions, cfg.capabilities or {},
        routine_only=conv_mod.ROUTINE_ONLY_PERMISSIONS)
    turn_interval = cfg.tuning.get("ladder_turn_interval") or DEFAULT_TURN_INTERVAL
    return {
        **list_row(info),
        "description": cfg.description,
        "instruction": instruction.read_text(encoding="utf-8") if instruction.exists() else "",
        # the project directory is, by convention, the first write root
        "workdir": str(cfg.fs_write_roots[0]) if cfg.fs_write_roots else "",
        "fs_read_roots": [str(r) for r in raw.get("fs_read_roots") or []],
        "fs_write_roots": [str(r) for r in raw.get("fs_write_roots") or []],
        "playbook": cfg.playbook_slug or None,
        "playbook_offer": playbook_offer.offer(info, bound_playbook=cfg.playbook_slug or None),
        # role → catalog model name; null falls back to `system_model`
        "models": {role: (cfg.models.get(role) or None) for role in ROUTINE_MODEL_ROLES},
        **effort_picker(server, cfg),
        "system_model": server.system_model or None,
        **decision_picker(server),
        "catalog": list(server.models.keys()),
        "catalog_meta": window_meta(server),
        "connections": dict(cfg.connections),
        # a binding the catalog no longer has stays listed, so the page can offer to clear it
        "machines": list(cfg.machines),
        "machine_catalog": privilege.catalog_rows(server),
        "root_check": cfg.root_check,
        "isolation": cfg.isolation,
        "permissions": permissions,
        "capabilities": capabilities,
        "rules": list(cfg.rules),
        "budgets": cfg.budgets,
        "deliberation": cfg.deliberation,
        "ladder": {**DEFAULT_LADDER, **(cfg.ladder or {})},
        "ladder_turn_interval": turn_interval,
        # null means DERIVED, not unset — hence the derived value beside it
        "oversight_turns": cfg.tuning.get("oversight_turns"),
        "oversight_turns_derived": oversight_turns_for(int(turn_interval)),
        "max_child_depth": cfg.budgets.get("max_child_depth"),
        "goals": list(last.goals) if last else [],
        "final": last.final if last else None,
        "runs": [{"run_id": r.run_id, "ts": r.ts, "state": r.state} for r in info.runs],
        "background": background_rows(request, slug),
        "problems": [*info.problems, *filter(None, [isolation.refusal(server, cfg)])],
    }


@router.delete("/conversations/{slug}")
async def delete_conversation(request: Request, slug: str) -> dict:
    """Delete a conversation, the background tasks it launched and its user in the virtual machine;
    409 mid-reply, or while that user is logged in. `home_kept` says why its home there could not
    be deleted, "" when nothing of it is left.
    """
    info = conversation_info(request, slug)
    guard_not_active(request, info, noun="conversation")
    await teardown_background(request, slug)
    try:
        kept = await broker.forget(broker.User("conversations", info.cfg.dir.name))
    except broker.BrokerError as exc:
        raise HTTPException(409, "this conversation is still in the virtual machine: close its "
                                 "screen, or wait until its last command has ended, then delete "
                                 f"it again ({exc})") from exc
    # in a thread: a long conversation is thousands of files, and this handler is on the loop
    await asyncio.to_thread(shutil.rmtree, info.cfg.dir)
    return {"ok": True, "home_kept": kept}


@router.get("/conversations/{slug}/phasegraph")
def phasegraph(request: Request, slug: str) -> dict:
    """The reply cycle (working ⇄ waiting for you) with the current node lit from the live run
    state, in the shape of the routines' phase graph. A conversation is a loop and writes no
    phase of its own, so the generic graph would never light a node.
    """
    last = conversation_info(request, slug).last_run
    return {"phases": [dict(s) for s in conv_mod.CONVERSATION_PHASES],
            "current": conv_mod.conversation_phase(last.state if last else None)}


@router.get("/conversations/{slug}/scripts")
def list_scripts(request: Request, slug: str) -> dict:
    """The conversation's own `scripts/*.py`, from the reader the engine's capabilities digest
    uses, so the page shows what a reply was told it could call.
    """
    return {"scripts": scripts.list_scripts(conversation_info(request, slug).cfg.dir)}


@router.get("/conversations/{slug}/artifacts")
def list_artifacts(request: Request, slug: str) -> list[dict]:
    """The deliverables this conversation's replies wrote."""
    return artifacts.list_artifacts(conversation_info(request, slug).cfg.dir)


@router.delete("/conversations/{slug}/artifacts")
def delete_artifact(request: Request, slug: str, path: str) -> dict:
    """Remove one deliverable. Attachments are the person's own uploads and are refused."""
    return artifacts.delete_artifact(conversation_info(request, slug).cfg.dir, path)


@router.get("/conversations/{slug}/file")
def get_file(request: Request, slug: str, path: str):
    """Serve one deliverable or attachment; nothing else in the dir is servable."""
    return artifacts.serve_file(conversation_info(request, slug).cfg.dir, path,
                                subdirs=(*artifacts.ARTIFACT_DIRS, "attachments"))
