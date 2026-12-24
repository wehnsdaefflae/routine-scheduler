"""WHO aborted a run: the actor vocabulary, the mark each door leaves, and the attribution the
engine's close-out reads back.

A signal carries no sender, so the actor says who it is BEFORE it signals: a door outside the
process writes `abort.json` into the run dir, a signal handler records itself in this process
(`record_signal`), and a parent killing a child sets that child's `AbortEvent` with the reason.
The mark is pid-stamped and never consumed — a resume reuses the run dir, and a parent and its
children close out in one process from one mark. Nothing here raises.
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple

from rsched.core.ids import now_iso
from rsched.core.paths import atomic_write_json, read_json

MARK_FILE = "abort.json"


class Actor(NamedTuple):
    """How the finish text names an actor, and the `cause` it files on the health stream."""

    named: str
    cause: str


#: The causes are `deathcause.classify_cause`'s vocabulary plus `parent_kill`: one word per
#: different investigation. `unknown` is kept for exactly the abort nobody established.
ACTORS: dict[str, Actor] = {
    "user": Actor("the user", "user_abort"),
    "parent": Actor("the parent run", "parent_kill"),
    "signal": Actor("a signal to the engine process", "signal_kill"),
    "unknown": Actor("an unrecorded signal", "unknown"),
}

#: What a signal handler in THIS process recorded. Process-wide and sticky like the abort flag it
#: accompanies: one signal stops every loop in the process, so each close-out may read it.
_SIGNAL: dict[str, str] = {"actor": "", "reason": ""}


@dataclass(frozen=True)
class Abort:
    """One resolved attribution: who aborted the run, why, and how long it went unseen."""

    actor: str
    reason: str
    #: Seconds between the door's stamp and the engine resolving this abort; None when no door
    #: moment exists to subtract from, which is not the same as instant. Out of equality: two
    #: aborts naming the same actor for the same reason are the same attribution.
    unseen_s: float | None = field(default=None, compare=False)

    @property
    def cause(self) -> str:
        """The health stream's one word for this actor."""
        return ACTORS.get(self.actor, ACTORS["unknown"]).cause

    @property
    def sentence(self) -> str:
        """The finish text: it names ONE actor, or says that nothing established one."""
        who = ACTORS.get(self.actor, ACTORS["unknown"]).named
        if self.actor == "unknown":
            return f"Run aborted by {who} (no actor left a record)."
        return f"Run aborted by {who}{f' — {self.reason}' if self.reason else ''}."


class AbortEvent(threading.Event):
    """A child run's abort event, carrying WHY its parent set it.

    The first reason set wins: a child killed on purpose must not be relabelled by the parent's
    exit sweep moments later.
    """

    reason: str = ""

    def set(self, reason: str = "") -> None:
        """Raise the flag; the FIRST reason given stands."""
        if reason and not self.reason:
            self.reason = reason
        super().set()


def record_signal(actor: str, reason: str) -> None:
    """Record who a signal this process caught is — the only witness of a stop no door wrote.

    The first record wins: a second signal arriving during the close-out must not rewrite it.
    """
    if actor and not _SIGNAL["actor"]:
        _SIGNAL.update(actor=actor, reason=reason)


def forget() -> None:
    """Drop this process's signal record — for a test process, which serves many runs."""
    _SIGNAL.update(actor="", reason="")


def write(run_dir: Path, *, actor: str, reason: str, pid: int | None) -> None:
    """Leave the mark a door owes the run it is about to signal. Best-effort.

    `pid` is the process about to be signalled. A door that does not know it writes nothing: an
    unstamped mark cannot be told from a stale one, and a later leg would read it as its own.
    """
    if not pid:
        return
    try:
        atomic_write_json(Path(run_dir) / MARK_FILE,
                          {"actor": actor, "reason": reason, "ts": now_iso(), "pid": pid})
    except OSError:
        pass        # never block the abort this is describing


def _unseen_s(stamp: object) -> float | None:
    """Seconds from the door's stamp to now, or None when the stamp is missing or unparseable.

    A stamp ahead of this clock is floored at zero: a negative wait did not happen.
    """
    if not isinstance(stamp, str) or not stamp:
        return None
    try:
        door = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    if door.tzinfo is None:
        door = door.replace(tzinfo=UTC)
    return max(0.0, round((datetime.now(UTC) - door).total_seconds(), 1))


def resolve(run_dir: Path, event: threading.Event | None = None) -> Abort:
    """Who aborted the run this engine is closing out.

    In order: the parent's kill with its reason, the door's mark for this pid, the signal this
    process recorded, a parent's bare stop, then `unknown`. The parent comes first because a
    signal aborts every loop in the process, while a child's own event is set by its parent alone.
    """
    if isinstance(event, AbortEvent) and event.is_set() and event.reason:
        return Abort("parent", event.reason)
    mark = read_json(Path(run_dir) / MARK_FILE)
    if (isinstance(mark, dict) and mark.get("actor") in ACTORS
            and mark.get("pid") == os.getpid()):
        return Abort(str(mark["actor"]), str(mark.get("reason") or ""),
                     _unseen_s(mark.get("ts")))
    if _SIGNAL["actor"]:
        return Abort(_SIGNAL["actor"], _SIGNAL["reason"])
    if event is not None and event.is_set():
        return Abort("parent", "the parent run stopped this child-task")
    return Abort("unknown", "")
