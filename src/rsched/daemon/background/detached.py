"""The lifecycle of detached background tasks (the `detach` action): intake → deliver → wake →
digest → gc, one idempotent pass per scheduler tick.

A detached task is a routine-shaped dir under `background_home` whose `routine.yaml` names the
owner that launched it, run as its own engine process so it outlives the owner's reply.
`DetachedManager` is the SINGLE writer of that home. All state is on disk, so a boot needs no
recovery beyond an ordinary tick. Full spec: docs/background-tasks.md.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
from datetime import UTC, datetime
from pathlib import Path

from rsched.config import DEFAULT_BUDGETS, RoutineConfig, ServerConfig, load_routine
from rsched.config.timezone import server_tz
from rsched.core.paths import atomic_write_json, atomic_write_yaml, read_json, read_yaml
from rsched.daemon.runner import Runner
from rsched.engine.children import build
from rsched.library.repo import head_commit
from rsched.runs import registry
from rsched.scheduling import pause

from . import delivery

log = logging.getLogger("rsched.daemon.background.detached")

#: A task's own budget, not its owner's: a conversation's per-reply window is sized for an
#: interactive handover and would starve a long job. Everything else is copied from the owner.
BACKGROUND_BUDGETS = {**DEFAULT_BUDGETS, "max_wall_clock_min": 60}
#: Action kinds stripped from the capabilities copied off the owner. A fire-and-forget task has no
#: use for library authoring, memory or a nested detach, and `write_util` would wait on an
#: approval nobody is there to give.
_STRIP_ACTIONS = ("write_util", "remove_util", "memory_read", "memory_write", "detach")
#: How long a delivered task's dir is kept.
DELIVERED_GRACE_S = 3600


class DetachedManager:
    """Owns the detached-task lifecycle; constructed with the shared server + runner and ticked
    by the Scheduler.
    """

    def __init__(self, server: ServerConfig, runner: Runner):
        self.server = server
        self.runner = runner
        self.home = server.background_home
        self.requests_dir = self.home / ".requests"
        self.requests_dir.mkdir(parents=True, exist_ok=True)

    async def tick(self) -> None:
        """One lifecycle pass. Never raises into the scheduler loop.

        A global PAUSE holds the two phases that START a run, intake and wake; the rest proceed,
        because a finished task's hand-back starts nothing and its result is already paid for.
        Held work is deferred, not dropped — each has its durable record on disk — so neither
        hold files a health event. The gate is here rather than at the scheduler's call site so
        the boot's `reconcile`, which runs before the tick loop's own pause check, obeys it too.
        """
        try:
            held = pause.paused(self.server)
            if not held:
                await self._intake()
            elif waiting := sorted(p.stem for p in self.requests_dir.glob("*.json")):
                log.debug("scheduling paused — detached intake held: %s", ", ".join(waiting))
            catalog = registry.scan(self.server, self.home)
            await delivery.deliver(self.runner, catalog)
            if not held:
                await delivery.wake(self.server, self.runner, catalog)
            else:
                log.debug("scheduling paused — owner wake held; deliveries still hand back")
            self._rebuild_digests(catalog)
            await self._gc(catalog)
        except Exception:
            log.exception("detached tick failed")

    async def reconcile(self) -> None:
        """The boot pass — a tick, pause hold included. Runs after the scheduler's orphan reap,
        which is what turns a task the last process left mid-run into a terminal one to deliver.
        """
        await self.tick()

    # -- intake -----------------------------------------------------------------------------

    async def _intake(self) -> None:
        """Turn each request file the engine left into a running task. A request is removed only
        once a run exists or none ever can, so a crash or a refused fire is retried.
        """
        for req_path in sorted(self.requests_dir.glob("*.json")):
            req = read_json(req_path)
            if not isinstance(req, dict) or not req.get("taskid") or not req.get("owner"):
                log.warning("detached: dropping malformed request %s", req_path.name)
                req_path.unlink(missing_ok=True)
                continue
            taskid = str(req["taskid"])
            task_dir = self.home / taskid
            try:
                if (self._already_fired(taskid, task_dir)
                        or await self._materialize_and_fire(req_path, task_dir, req)):
                    req_path.unlink(missing_ok=True)
            except Exception:
                log.exception("detached: intake of %s failed — leaving request for retry", taskid)

    def _already_fired(self, taskid: str, task_dir: Path) -> bool:
        """Keyed on RUN existence, not dir existence: a crash between materialize and fire leaves
        a dir with no run, which must still be fired.
        """
        if self.runner.is_active("background", taskid):
            return True
        runs = task_dir / "runs"
        return runs.is_dir() and any((d / "status.json").exists()
                                     for d in runs.iterdir() if d.is_dir())

    async def _materialize_and_fire(self, req_path: Path, task_dir: Path, req: dict) -> bool:
        """True once the request is handled: fired, or dropped as unrunnable or withdrawn. The
        disk work runs in a thread, because on the loop thread it stalls every request and tick.
        """
        taskid = str(req["taskid"])
        cfg = await asyncio.to_thread(self._materialize, taskid, task_dir, req)
        if cfg is None:
            return True
        # A cancel withdraws the request from this same loop thread, and nothing is awaited
        # between this check and the fire: whoever was told "cancelled" never gets a run.
        if not req_path.exists():
            log.info("detached: %s was withdrawn while it was being made", taskid)
            await asyncio.to_thread(shutil.rmtree, task_dir, ignore_errors=True)
            return True
        rid = await self.runner.fire(cfg, reason="detached")
        if rid is None:
            return False
        log.info("detached fired task=%s workflow=%s owner=%s run=%s", taskid,
                 cfg.workflow_slug, req["owner"].get("slug"), rid)
        return True

    def _materialize(self, taskid: str, task_dir: Path, req: dict) -> RoutineConfig | None:
        """Write the task dir and its routine.yaml; the loaded config, or None when there is
        nothing to run — the owner is gone, or the dir does not load.
        """
        owner = req["owner"]
        owner_dir = Path(owner["dir"])
        if not (owner_dir / "routine.yaml").exists():
            log.warning("detached: owner %s of %s is gone — dropping request",
                        owner.get("slug"), taskid)
            return None
        workflow = str(req.get("workflow") or "general-task")
        for sub in ("state", "inbox", "artifacts"):
            (task_dir / sub).mkdir(parents=True, exist_ok=True)
        build.materialize_to_disk(self.server, workflow, task_dir, str(req.get("prompt") or ""))
        atomic_write_yaml(task_dir / "routine.yaml",
                          self._task_yaml(taskid, req, owner_dir, workflow))
        cfg, problems = load_routine(task_dir)
        if cfg is None:
            log.error("detached: task %s has an unloadable routine.yaml (%s)",
                      taskid, "; ".join(problems))
        return cfg

    def _task_yaml(self, taskid: str, req: dict, owner_dir: Path, workflow: str) -> dict:
        """The task's routine.yaml: the owner's models, isolation, permissions, capabilities and
        folders under the task's own budget. Read raw off the owner's file, so only what it SETS
        is copied.
        """
        raw = read_yaml(owner_dir / "routine.yaml", {})
        label = str(req.get("label") or taskid)
        cfg: dict = {
            "name": label,
            "slug": taskid,
            "description": f"background task for {req['owner'].get('slug', '?')}: {label}",
            "enabled": True,
            "schedule": {"cron": "", "tz": raw.get("schedule", {}).get("tz", server_tz())},
            "workflow": {"library_slug": workflow,
                         "library_commit": head_commit(self.server.libraries_home)},
            "owner": {"slug": str(req["owner"].get("slug", "")), "dir": str(owner_dir)},
            **({"models": raw["models"]} if raw.get("models") else {}),
            # left out, the task would run in the jail its owner was moved out of
            **({"isolation": raw["isolation"]} if "isolation" in raw else {}),
            "permissions": list(raw.get("permissions") or []),
            "capabilities": _strip_capabilities(raw.get("capabilities")),
            "budgets": dict(BACKGROUND_BUDGETS),
            "retention": {"keep_runs": 5},
        }
        # The owner's config roots, then the folders its RUN was granted: those live in the run's
        # overlay, so the request carries them.
        granted = req.get("granted_roots") or {}
        for key in ("fs_read_roots", "fs_write_roots"):
            roots = list(dict.fromkeys([*(raw.get(key) or []), *(granted.get(key) or [])]))
            if roots:
                cfg[key] = roots
        return cfg

    # -- digest -----------------------------------------------------------------------------

    def _rebuild_digests(self, catalog: dict[str, registry.RoutineInfo]) -> None:
        """Bring every owner's `state/background.json` — its own view of its tasks — up to date."""
        by_owner: dict[str, tuple[Path, list[dict]]] = {}
        for taskid, info in catalog.items():
            owner = delivery.owner_of(info.cfg)
            owner_dir = owner.live_dir
            if not owner.slug or owner_dir is None:
                continue
            last = info.last_run
            row = {"taskid": taskid, "label": info.cfg.name or taskid,
                   "state": (last.state if last else "pending"),
                   "run_id": (last.run_id if last else ""),
                   "started": (last.ts if last else ""),
                   "delivered": delivery.marker(info.cfg.dir).exists()}
            by_owner.setdefault(owner.slug, (owner_dir, []))[1].append(row)
        for owner_dir, rows in by_owner.values():
            rows.sort(key=lambda r: r["started"])
            _write_digest_if_changed(owner_dir, rows)

    # -- gc ---------------------------------------------------------------------------------

    async def _gc(self, catalog: dict[str, registry.RoutineInfo]) -> None:
        """Remove each task dir delivered longer ago than the grace window, once its owner has
        drained the message, and empty the digest of an owner left with no task.
        """
        now = datetime.now(UTC).timestamp()
        cleared: dict[str, delivery.Owner] = {}
        for taskid, info in catalog.items():
            try:
                delivered = delivery.marker(info.cfg.dir).stat().st_mtime
            except OSError:
                continue   # not delivered yet
            owner = delivery.owner_of(info.cfg)
            if now - delivered < DELIVERED_GRACE_S or delivery.message_pending(owner, taskid):
                continue
            # a whole task dir — its runs and artifacts — so off the loop thread
            await asyncio.to_thread(shutil.rmtree, info.cfg.dir, ignore_errors=True)
            if owner.slug:
                cleared[owner.slug] = owner
            log.info("detached gc removed task=%s", taskid)
        if not cleared:
            return   # the second scan below is only for a tick that removed something
        remaining = {delivery.owner_of(info.cfg).slug
                     for info in registry.scan(self.server, self.home).values()}
        for slug, owner in cleared.items():
            if slug not in remaining and owner.live_dir is not None:
                _write_digest_if_changed(owner.live_dir, [])


def _write_digest_if_changed(owner_dir: Path, rows: list[dict]) -> None:
    path = owner_dir / "state" / "background.json"
    if read_json(path) != rows:
        atomic_write_json(path, rows)


def _strip_capabilities(caps: object) -> dict:
    """The owner's capabilities without the action kinds a task must not have; {} for a block
    that is missing or not a mapping.
    """
    if not isinstance(caps, dict):
        return {}
    out = dict(caps)
    if isinstance(out.get("actions"), list):
        out["actions"] = [a for a in out["actions"] if a not in _STRIP_ACTIONS]
    return out
