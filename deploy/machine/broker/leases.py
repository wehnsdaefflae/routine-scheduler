"""A lease: one open connection that needs the machine. It ends when its holder hangs up or when the
broker ends it, whichever is first, and that reason is the one everybody is told.
"""

from __future__ import annotations

import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass, field

from .tree import Entry
from .users import User
from .wire import RefusalError

HUNG_UP = "hung_up"
#: The reasons for which the machine itself goes, under whatever still runs in it.
MACHINE_GOES = ("lost", "power_off", "stopping")


@dataclass(eq=False)
class Lease:
    """`parent` is the run a call belongs to; `epoch` the running period of the machine it holds."""

    kind: str
    user: User
    since: float
    run_id: str = ""
    parent: Lease | None = None
    tree: tuple[Entry, ...] = ()
    id: str = field(default_factory=lambda: secrets.token_hex(16))
    epoch: int = 0
    waiting: bool = True
    why: str = ""
    message: str = ""
    over: threading.Event = field(default_factory=threading.Event)
    #: Called once, when it ends: how a command in progress is stopped.
    on_over: Callable[[], None] | None = None
    #: Cuts the holder's connection, for one that does not take what it is sent.
    cut: Callable[[], None] = lambda: None
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def end(self, why: str, message: str = "") -> None:
        """End it for `why`; no effect on one that is over."""
        with self._lock:
            if self.over.is_set():
                return
            self.why, self.message = why, message
            self.over.set()
            stop = self.on_over
        if stop is not None:
            stop()

    def when_over(self, stop: Callable[[], None]) -> None:
        """Have `stop` called at the end, at once when it is over already."""
        with self._lock:
            self.on_over = stop
            over = self.over.is_set()
        if over:
            stop()

    def refuse_if_over(self) -> None:
        """Raise when there is nobody left to work for."""
        if self.over.is_set():
            raise RefusalError("lost", self.message or "the caller hung up")

    def describe(self) -> dict:
        """Its row in the operator's list of who needs the machine."""
        return {"kind": self.kind, "user": str(self.user),
                "run_id": self.parent.run_id if self.parent else self.run_id,
                "since": self.since, "waiting": self.waiting}
