"""The global scheduling pause: a durable sentinel the operator toggles. While it exists the
daemon starts nothing by itself, and every self-starting path owes it a check:

- SKIPPED, never made up: a scheduled fire, and a one-shot that comes due (each leaves a record);
- HELD until it lifts: trigger intake, a detached background task's start and wake, and the
  reap's two automatic legs (the stranded-message wake and the restart re-open);
- NOT held: the reap's single SIGKILL retry, the one recovery that run is owed, and a manual
  "run now", the operator's explicit override.
"""

from __future__ import annotations

import contextlib
import logging
from pathlib import Path
from uuid import uuid4

from rsched.config import ServerConfig

log = logging.getLogger("rsched.scheduling.pause")


def sentinel_path(server: ServerConfig) -> Path:
    """Where the pause flag lives: beside the restart sentinel, in the dot-dir the registry
    scan ignores, so it survives a daemon restart.
    """
    return server.routines_home / ".control" / "pause.request"


def paused(server: ServerConfig) -> bool:
    """True while the operator's pause sentinel exists: every self-starting path asks this."""
    return sentinel_path(server).exists()


def holds_automatic_leg(server: ServerConfig, what: str, who: str) -> bool:
    """True when the pause holds an AUTOMATIC run leg, said once per attempt in the log.

    Held, never dropped — the leg's cause stays durable and it happens after the pause lifts —
    so no health event is filed; at DEBUG because the reap asks often enough that one standing
    fact would otherwise fill the log.
    """
    if not paused(server):
        return False
    log.debug("scheduling paused — %s held for %s; its state stays durable", what, who)
    return True


def generation(server: ServerConfig) -> str:
    """The id of the current pause cycle, "" when not paused. A run marked with it at the
    pause click is held only for as long as that same cycle lasts.
    """
    try:
        return sentinel_path(server).read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return ""


def set_paused(server: ServerConfig, value: bool) -> None:
    """Set or lift the pause. Idempotent: pausing a paused instance keeps its generation."""
    path = sentinel_path(server)
    if not value:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(FileExistsError), path.open("x", encoding="utf-8") as handle:
        handle.write(uuid4().hex + "\n")
