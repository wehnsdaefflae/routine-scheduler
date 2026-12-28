"""The screens the operator has open. Each is one lease on the machine, which wakes it and keeps it
awake, and lasts as long as somebody is connected to it.

The page opens the lease first and the screen's socket afterwards, so a machine that cannot start
says why on the page instead of leaving an empty frame. A lease whose socket never comes, or whose
last one has gone, is given back after a moment: nothing a closed tab leaves behind may keep the
machine running.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets
from collections.abc import Iterator
from dataclasses import dataclass, field

from rsched.web.screens.screen import SCREEN_TOKEN

from . import broker

log = logging.getLogger("rsched.web.machine")

#: How long a lease waits for a socket: long enough for a frame to load or to connect again.
UNWATCHED_S = 20.0


@dataclass(eq=False)
class _Viewer:
    """One lease and who watches through it."""

    token: str
    connection: broker.Connection
    sockets: int = 0
    unwatched: asyncio.TimerHandle | None = None
    listening: asyncio.Task | None = field(default=None, repr=False)


class Viewers:
    """Every screen opened from this console (`app.state.machine_viewers`)."""

    def __init__(self) -> None:
        self._open: dict[str, _Viewer] = {}

    async def open(self, user: broker.User) -> dict[str, str]:
        """Wake the machine and open `user`'s screen: the lease to watch it through, and the
        screen's token, by which the page knows when that screen is gone. BrokerError with the
        reason when there is none.
        """
        connection, answer = await broker.hold("viewer", timeout_s=broker.OPEN_TIMEOUT_S,
                                               user=user.wire())
        token = str(answer.get("token") or "")
        if not SCREEN_TOKEN.fullmatch(token):
            await connection.close()
            raise broker.BrokerError("the machine's broker opened a screen without a usable token")
        lease = secrets.token_hex(16)
        viewer = _Viewer(token, connection)
        self._open[lease] = viewer
        viewer.listening = asyncio.create_task(self._until_ended(lease, viewer))
        self._start_waiting(lease, viewer)
        return {"lease": lease, "token": token}

    @contextlib.contextmanager
    def watching(self, lease: str) -> Iterator[str | None]:
        """The token of the lease's screen, kept open while the block runs; None for a lease that
        is over.
        """
        viewer = self._open.get(lease)
        if viewer is None:
            yield None
            return
        viewer.sockets += 1
        if viewer.unwatched is not None:
            viewer.unwatched.cancel()
            viewer.unwatched = None
        try:
            yield viewer.token
        finally:
            viewer.sockets -= 1
            if not viewer.sockets and self._open.get(lease) is viewer:
                self._start_waiting(lease, viewer)

    def _start_waiting(self, lease: str, viewer: _Viewer) -> None:
        viewer.unwatched = asyncio.get_running_loop().call_later(
            UNWATCHED_S, self._give_back, lease)

    def _give_back(self, lease: str) -> None:
        """End a lease nobody watches: its listener closes the connection on the way out."""
        viewer = self._open.pop(lease, None)
        if viewer is not None and viewer.listening is not None:
            viewer.listening.cancel()

    async def _until_ended(self, lease: str, viewer: _Viewer) -> None:
        """Hold the connection until the broker ends the lease or this console gives it back."""
        try:
            while (message := await viewer.connection.next()) is not None:
                if message.get("event") == "ended":
                    log.info("a screen was closed by the machine: %s", message.get("message"))
                    break
        except broker.BrokerError as exc:
            log.warning("a screen's lease broke off: %s", exc)
        finally:
            self._open.pop(lease, None)
            if viewer.unwatched is not None:
                viewer.unwatched.cancel()
            await viewer.connection.close()

    async def close(self) -> None:
        """Give every lease back; the console is going down."""
        listening = [viewer.listening for viewer in self._open.values() if viewer.listening]
        for lease in list(self._open):
            self._give_back(lease)
        await asyncio.gather(*listening, return_exceptions=True)
