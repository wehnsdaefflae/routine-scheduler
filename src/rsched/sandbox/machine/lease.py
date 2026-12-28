"""The lease a run holds on the virtual machine while it works: an open connection to its broker,
whose end — the engine's death included — logs the run's user off and ends its commands.

It is held from before the first turn until after the outcome script. While the run waits for a
person or is paused it is given back as soon as no command is in flight, and opened again by the
next command or at the wait's end. A machine that ended in between is asked for anew.
"""

from __future__ import annotations

import contextlib
import logging
import select
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager

from rsched.sandbox.refusal import SandboxRefusal

from .client import Connection, MachineError, control_dir

log = logging.getLogger("rsched.sandbox.machine.lease")

#: How often a wait for the machine asks whether the run is stopping.
_POLL_S = 0.5
#: How long the broker may say nothing before it counts as gone. It says so when it waits.
_SILENCE_S = 180.0


class MachineUnavailableError(SandboxRefusal):
    """The run has no lease on the machine, so no command of it can run there."""


class RunLease:
    """One run's lease, shared by its whole tree of child runs. `tree` names the folders the run
    sees, asked at every opening; `screen` has the run's screen opened with it; `aborted` ends a
    wait for the machine with the run.
    """

    def __init__(self, user: dict[str, str], run_id: str, *, screen: bool,
                 tree: Callable[[], list[dict]],
                 aborted: Callable[[], bool] = lambda: False) -> None:
        self._request = {"op": "run", "user": user, "run_id": run_id, "screen": screen}
        self._tree = tree
        self._aborted = aborted
        self._lock = threading.RLock()
        self._connection: Connection | None = None
        self._id = ""
        self._commands = 0
        self._waits = 0

    def id(self) -> str:
        """The open lease, opened when it is not. Raises `MachineUnavailableError`."""
        with self._lock:
            if self._connection is not None and self._ended():
                self._release()
            if self._connection is None:
                self._open()
            return self._id

    def _ended(self) -> bool:
        """Has the broker ended the lease? It speaks on this connection for no other reason."""
        connection = self._connection
        if connection is None or not select.select([connection.sock], [], [], 0)[0]:
            return False
        try:
            said = connection.next() or {}
        except (MachineError, TimeoutError) as exc:
            said = {"message": str(exc)}
        log.warning("the run's lease on the virtual machine ended: %s",
                    said.get("message") or "its broker is gone")
        return True

    def _open(self) -> None:
        connection = None
        try:
            connection = Connection(control_dir(), {**self._request, "tree": self._tree()},
                                    timeout=_POLL_S)
            granted = self._granted(connection)
        except BaseException as exc:
            if connection is not None:
                connection.close()
            if isinstance(exc, MachineError):
                raise MachineUnavailableError(
                    f"the virtual machine is not available to this run: {exc}") from None
            raise
        self._connection, self._id = connection, str(granted["lease"])
        if why := granted.get("screen_error"):
            log.warning("the run's screen is not open: %s", why)

    def _granted(self, connection: Connection) -> dict:
        """The broker's grant, however long the machine takes to start."""
        heard = time.monotonic()
        while True:
            try:
                answer = connection.next()
            except TimeoutError:
                if self._aborted():
                    raise MachineError("stopped", "the run was stopped while it waited") from None
                if time.monotonic() - heard > _SILENCE_S:
                    raise MachineError("silent", "its broker does not answer") from None
                continue
            if answer is None:
                raise MachineError("silent", "its broker ended the connection")
            if answer.get("ok"):
                return answer
            heard = time.monotonic()

    def _release(self) -> None:
        if self._connection is not None:
            self._connection.close()
        self._connection, self._id = None, ""

    @contextlib.contextmanager
    def _counted(self, what: str) -> Iterator[None]:
        with self._lock:
            setattr(self, what, getattr(self, what) + 1)
            self._settle()
        try:
            yield
        finally:
            with self._lock:
                setattr(self, what, getattr(self, what) - 1)
                self._settle()

    def _settle(self) -> None:
        """Give the lease back when the run is waiting and nothing of it is running."""
        if self._waits and not self._commands:
            self._release()

    def command(self) -> AbstractContextManager[None]:
        """Entered while a command is composed and runs: the lease is not given back under it."""
        return self._counted("_commands")

    @contextlib.contextmanager
    def waiting(self) -> Iterator[None]:
        """Entered while the run waits for a person or is paused. Afterwards the lease is opened
        again at once; when that fails the run goes on, and its next command says why.
        """
        with self._counted("_waits"):
            yield
        if not self._aborted():
            with contextlib.suppress(SandboxRefusal):
                self.id()

    def close(self) -> None:
        """The run is over."""
        with self._lock:
            self._release()
