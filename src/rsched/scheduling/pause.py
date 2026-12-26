"""The global scheduling pause: a durable sentinel of the operator or a drain. While it exists the
daemon starts nothing by itself, and every self-starting path owes it a check:

- SKIPPED, never made up: a scheduled fire, and a one-shot that comes due (each leaves a record);
- HELD until it lifts: trigger intake, the next member of a lane's chain in flight, a detached
  background task's start and wake, and the reap's two automatic legs (the stranded-message wake
  and the restart re-open);
- NOT held: the reap's single SIGKILL retry, the one recovery that run is owed, and a manual
  "run now", the operator's explicit override.

Who may lift it: a pause is the OPERATOR'S unless a record beside the sentinel names the drains that
hold it. A drain's pause ends with the last of its holders; the operator's click ends any pause, and
his pause click makes any pause his own. A record that cannot be read counts as none, so a doubt
leaves scheduling paused.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from rsched.config import ServerConfig
from rsched.core.paths import atomic_write_json, file_lock, read_json

log = logging.getLogger("rsched.scheduling.pause")

#: The holder's name of a pause no drain accounts for; no drain may call itself this.
OPERATOR = "operator"


@dataclass(frozen=True)
class Hold:
    """What a drain found and holds: the pause cycle it waits under, and whether scheduling was
    already paused when it came.
    """

    cycle: str
    was_paused: bool


def sentinel_path(server: ServerConfig) -> Path:
    """Where the pause flag lives: beside the restart sentinel, in the dot-dir the registry
    scan ignores, so it survives a daemon restart.
    """
    return server.routines_home / ".control" / "pause.request"


def _record_path(server: ServerConfig) -> Path:
    """Which drains hold the pause, and of which cycle: a record left from another cycle is void."""
    return sentinel_path(server).with_name("pause.holders.json")


@contextlib.contextmanager
def _writing(server: ServerConfig) -> Iterator[None]:
    """One writer at a time: the console and any number of drains. It goes on without the lock
    after a few seconds, because a writer that hangs must not keep the operator from pausing.
    """
    with file_lock(sentinel_path(server).with_name(".pause.lock"), timeout=5):
        yield


def paused(server: ServerConfig) -> bool:
    """True while the pause sentinel exists: every self-starting path asks this."""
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


def holders(server: ServerConfig) -> list[str]:
    """Who holds the pause: nobody, `OPERATOR` alone, or the drains by name."""
    if not paused(server):
        return []
    record = read_json(_record_path(server))
    if isinstance(record, dict) and record.get("cycle") == generation(server):
        names = record.get("holders")
        if isinstance(names, list) and names:
            return sorted(str(name) for name in names)
    return [OPERATOR]


def set_paused(server: ServerConfig, value: bool) -> None:
    """The operator's own switch: pause, or lift whoever's pause there is. Idempotent: pausing a
    paused instance keeps its generation, and makes a drain's pause his.
    """
    with _writing(server):
        if value:
            _write_sentinel(server, uuid4().hex)
        else:
            sentinel_path(server).unlink(missing_ok=True)
        _record_path(server).unlink(missing_ok=True)


def hold(server: ServerConfig, name: str) -> Hold:
    """Pause scheduling for the drain `name`, or join the drains that already do. The operator's
    pause is waited under and not joined: it is his alone to lift.
    """
    with _writing(server):
        current = holders(server)
        if current == [OPERATOR]:
            return Hold(generation(server), was_paused=True)
        cycle = generation(server) if current else uuid4().hex
        # The record first: a pause is never seen, even for a moment, without who holds it.
        _write_record(server, cycle, [*current, name])
        _write_sentinel(server, cycle)
        return Hold(cycle, was_paused=bool(current))


def release(server: ServerConfig, name: str) -> bool:
    """End the hold of the drain `name`, and the pause with its last holder. False, and nothing
    changed, when it holds none.
    """
    with _writing(server):
        current = holders(server)
        if name == OPERATOR or name not in current:
            return False
        if rest := [other for other in current if other != name]:
            _write_record(server, generation(server), rest)
        else:
            sentinel_path(server).unlink(missing_ok=True)
            _record_path(server).unlink(missing_ok=True)
        return True


def lifted_since(server: ServerConfig, cycle: str) -> bool:
    """True once the pause of `cycle` has ended, even when another has begun: runs may have
    started in between.
    """
    return not paused(server) or generation(server) != cycle


def _write_record(server: ServerConfig, cycle: str, names: list[str]) -> None:
    atomic_write_json(_record_path(server), {"cycle": cycle, "holders": sorted(set(names))})


def _write_sentinel(server: ServerConfig, cycle: str) -> None:
    """Begin a pause cycle; a sentinel already there keeps its own."""
    path = sentinel_path(server)
    path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(FileExistsError), path.open("x", encoding="utf-8") as handle:
        handle.write(cycle + "\n")
