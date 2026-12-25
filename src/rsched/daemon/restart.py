"""The graceful self-restart: its request sentinel, when it may fire, and the mark a deliberate exit
leaves for the next boot.

A pending restart never blocks a start and never kills a run: the daemon keeps scheduling until
nothing has been active for `RESTART_IDLE_S`, then signals itself, and the supervisor relaunches it
on the new code. An external shutdown (a deploy, a container replacement) waits for none of this;
it only leaves the mark, by which the next boot re-opens the runs it cut (`reap/resume.py`).
"""

from __future__ import annotations

import logging
import os
import signal
from pathlib import Path
from typing import Literal

from rsched.config import ServerConfig
from rsched.core.ids import now_iso
from rsched.core.paths import atomic_write_json, read_json

log = logging.getLogger("rsched.restart")

#: The states of a run waiting on a person. A queued run is not one: it waits for a slot and is
#: about to work, so a restart waits for it like for any active run.
PARKED = ("waiting_user", "paused")

#: How long nothing may have been active before a pending restart fires.
RESTART_IDLE_S = 10

#: What a tick does about a restart: nothing is pending, a parked run holds it off, the quiet gap
#: has not come yet, or exit now.
Action = Literal["idle", "defer", "wait", "restart"]


def sentinel_path(server: ServerConfig) -> Path:
    """Where a restart is requested: the file existing is the whole request. The registry scan skips
    this dot-dir.
    """
    return server.routines_home / ".control" / "restart.request"


def restart_requested(server: ServerConfig) -> bool:
    return sentinel_path(server).exists()


def request(server: ServerConfig, via: str) -> None:
    """Ask for a restart; `via` says who did, for a person reading the file."""
    atomic_write_json(sentinel_path(server), {"ts": now_iso(), "via": via})


def clear_request(server: ServerConfig) -> None:
    """Withdraw the request; harmless when there is none."""
    sentinel_path(server).unlink(missing_ok=True)


def restart_action(requested: bool, active_states: list[str], idle_long_enough: bool) -> Action:
    """What this tick does about a restart. "defer" and "wait" both keep scheduling normally; only
    "restart" exits.

    `idle_long_enough` is the caller's clock: whether `active_states` has been empty for
    `RESTART_IDLE_S`. A parked run defers with no deadline, so a restart never cuts into a dialogue.
    """
    if not requested:
        return "idle"
    if any(s in PARKED for s in active_states):
        return "defer"
    if active_states:
        return "wait"
    return "restart" if idle_long_enough else "wait"


def shutdown_mark_path(server: ServerConfig) -> Path:
    """Where a deliberate shutdown leaves its mark for the next boot."""
    return _mark_path(server.routines_home)


def _mark_path(routines_home: Path) -> Path:
    return routines_home / ".control" / "shutdown.mark"


def mark_deliberate_shutdown(server: ServerConfig, reason: str) -> None:
    """Record that this exit was asked for: to the next boot a restart, an OOM kill and a crash are
    the same dead pid, and only this mark tells them apart.

    Never raises: a mark that cannot be written costs the next boot a cause, not this shutdown.
    """
    path = shutdown_mark_path(server)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(path, {"ts": now_iso(), "reason": reason, "pid": os.getpid()})
    except OSError as exc:
        log.warning("could not write shutdown mark (%s): %s", path, exc)


def mark_graceful_exit(server: ServerConfig) -> None:
    """Mark an exit asked for from outside. Called where every graceful exit passes, the web app's
    shutdown; an ungraceful kill runs no Python and rightly leaves no mark.

    A mark already there stays: `trigger_shutdown` wrote its more specific reason in this same exit.
    """
    if shutdown_mark_path(server).exists():
        return
    mark_deliberate_shutdown(server, "external shutdown (SIGTERM)")


def read_shutdown_mark(routines_home: Path) -> dict | None:
    """The mark the last exit left, or None — and consume it: a mark describes one exit, and left in
    place it would turn a later crash into that same restart.
    """
    path = _mark_path(routines_home)
    mark = read_json(path)
    if not isinstance(mark, dict):
        return None
    try:
        path.unlink()
    except OSError as exc:
        log.warning("shutdown mark %s could not be consumed: %s", path, exc)
    return mark


def clear_shutdown_mark(routines_home: Path) -> None:
    """Expire the mark at the end of a boot, whether or not an orphan read it. A clean drain orphans
    nothing, so without this its mark would survive to mislabel the next crash.
    """
    path = _mark_path(routines_home)
    try:
        path.unlink(missing_ok=True)      # absent when an orphan already consumed it
    except OSError as exc:
        log.warning("shutdown mark %s could not be expired: %s", path, exc)


def trigger_shutdown(server: ServerConfig, reason: str = "self-update restart") -> None:
    """Mark this exit, then signal this process to shut down gracefully (uvicorn handles SIGTERM).
    The mark comes first: after the signal there is no later moment to write it.
    """
    mark_deliberate_shutdown(server, reason)
    log.warning("self-update: drained — signalling graceful shutdown to restart on new code")
    signal.raise_signal(signal.SIGTERM)
