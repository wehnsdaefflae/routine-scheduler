"""Handing a finished background task back to the owner that started it, and waking that owner.

The inbox message is written BEFORE the `delivered.json` marker with no await between, so the
marker never exists without its message; a crash in the gap re-delivers under the same
deterministic filename, so the owner still ends up with exactly one. Artifacts land through the
shared hand-back (`runs/handback.py`), namespaced by task and idempotent. Delivering starts no
run; only `wake` does, and only for an idle owner.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import NamedTuple

from rsched.config import RoutineConfig, ServerConfig, load_routine
from rsched.core.ids import now_iso
from rsched.core.paths import atomic_write_json
from rsched.daemon import active_runs
from rsched.daemon.engine_process import pid_alive
from rsched.daemon.runner import Runner
from rsched.messages import channels, inbox
from rsched.runs import handback, registry

log = logging.getLogger("rsched.daemon.background.delivery")


class Owner(NamedTuple):
    """Who a task reports back to — a conversation or a routine — as its routine.yaml records it."""

    slug: str
    dir: Path | None

    @property
    def live_dir(self) -> Path | None:
        """The owner's directory while it is still one a run could be started in, else None."""
        return self.dir if self.dir and (self.dir / "routine.yaml").exists() else None


def owner_of(cfg: RoutineConfig) -> Owner:
    """The owner `cfg`'s task was started by; empty where the record is missing or broken."""
    raw = cfg.owner or {}
    return Owner(slug=str(raw.get("slug") or ""),
                 dir=Path(raw["dir"]) if raw.get("dir") else None)


def marker(task_dir: Path) -> Path:
    """The file whose presence says this task has been handed back."""
    return task_dir / "delivered.json"


def message_pending(owner: Owner, taskid: str) -> bool:
    """Is THIS task's message still waiting in its owner's inbox? Keyed by its deterministic
    name, so it asks about one delivery rather than about the inbox in general.
    """
    return owner.dir is not None and (
        owner.dir / "inbox" / f"msg-{_message_name(taskid)}.json").exists()


def _message_name(taskid: str) -> str:
    return f"bg-{taskid}"


async def deliver(runner: Runner, catalog: dict[str, registry.RoutineInfo]) -> None:
    """Hand back every finished task not handed back yet; one that fails is retried next tick."""
    for taskid, info in catalog.items():
        if marker(info.cfg.dir).exists():
            continue
        state = _ended_as(runner, info)
        if state is None:
            continue
        try:
            await _deliver_one(taskid, info, state)
        except Exception:
            log.exception("detached: delivery of %s failed — will retry next tick", taskid)


def _ended_as(runner: Runner, info: registry.RoutineInfo) -> str | None:
    """The terminal state to deliver, or None while the task is live. A dead pid nobody tracks
    reads as `failed`: a task that crashed without a finish never writes a terminal state.
    """
    last = info.last_run
    if last is None:
        return None
    if last.state in registry.TERMINAL_STATES:
        return last.state
    if not runner.is_active("background", info.slug) and not pid_alive(last.pid):
        return "failed"
    return None


async def _deliver_one(taskid: str, info: registry.RoutineInfo, state: str) -> None:
    task_dir = info.cfg.dir
    owner = owner_of(info.cfg)
    owner_dir = owner.live_dir
    if owner_dir is None:
        atomic_write_json(marker(task_dir), {"ts": now_iso(), "owner": "missing"})
        log.info("detached: owner of %s missing at delivery — dropped", taskid)
        return
    # Off the loop: a blocking copytree on the daemon's loop thread stalls every other tick.
    paths = await asyncio.to_thread(handback.collect, task_dir / handback.SUBDIR, owner_dir,
                                    handback.BACKGROUND, taskid)
    # Message first, marker second, no await between (module docstring). `handback` is the record
    # a branch's hand-back files too: the owner's chat renders both as one card off these facts.
    inbox.file_message(owner_dir, _message_text(info, state, taskid, paths),
                       via="background", name=_message_name(taskid),
                       extra={"handback": {"slug": taskid,
                                           "name": info.cfg.name or taskid,
                                           "paths": list(paths)}})
    atomic_write_json(marker(task_dir), {"ts": now_iso(), "state": state, "owner": owner.slug})
    log.info("detached delivered task=%s state=%s owner=%s artifacts=%d",
             taskid, state, owner.slug, len(paths))


def _message_text(info: registry.RoutineInfo, state: str, taskid: str,
                  paths: tuple[str, ...]) -> str:
    label = info.cfg.name or taskid
    verb = {"aborted": "was cancelled"}.get(state, state)
    return handback.text(
        headline=f"[background task {verb}] The detached task “{label}” {verb}.",
        summary=info.last_run.summary if info.last_run else "",
        paths=paths,
        follow_on="Relay this result to me. (Full status of your background tasks is in "
                  "`state/background.json`.)")


async def wake(server: ServerConfig, runner: Runner,
               catalog: dict[str, registry.RoutineInfo]) -> None:
    """Resume every idle owner of a delivered task that holds a message its resumed leg drains.

    Driven by state, not by the delivery, so it also catches an owner that finished its reply just
    after the message was written. A live owner drains the message at its next turn boundary.
    """
    seen: set[str] = set()
    for info in catalog.values():
        if not marker(info.cfg.dir).exists():
            continue
        owner = owner_of(info.cfg)
        if not owner.slug or owner.slug in seen:
            continue
        seen.add(owner.slug)
        if owner.live_dir is not None:
            await _wake_owner(server, runner, owner.live_dir, owner.slug)


async def _wake_owner(server: ServerConfig, runner: Runner, owner_dir: Path, slug: str) -> None:
    if runner.draining or runner.is_active(active_runs.home_of(server, owner_dir), slug):
        return
    # Asked about exactly what a RESUMED leg drains. Any other message waiting is a fresh run's
    # freight: a wake for it would consume nothing, so every later tick would wake the owner again.
    if not inbox.has_pending_messages(owner_dir, vias=channels.LIVE_MESSAGE_VIAS):
        return
    owner_cfg, _ = load_routine(owner_dir)
    if owner_cfg is None:
        return
    rid = await runner.resume_terminal(owner_cfg, reason="detached")
    if rid:
        log.info("detached woke owner=%s run=%s", slug, rid)
