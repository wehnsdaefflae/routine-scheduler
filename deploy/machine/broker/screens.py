"""The open screens: one per user, at most so many at once, each behind a socket whose random name
is its key. The name goes with the screen, so an old one opens nothing.
"""

from __future__ import annotations

import contextlib
import logging
import secrets
import socket
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .guest import Guest, GuestLostError, GuestRefusedError
from .leases import Lease
from .wire import RefusalError, Wire

log = logging.getLogger("machine.broker")


@dataclass(eq=False)
class Screen:
    """One user's open screen. `users` are the leases it may not be taken from."""

    name: str
    uid: int
    since: float
    last_used: float
    door: Door
    users: dict[str, Lease] = field(default_factory=dict)


class Door:
    """A Unix socket that carries each connection to one screen in the guest, as raw RFB."""

    def __init__(self, directory: Path, guest: Guest, uid: int) -> None:
        self.token = secrets.token_hex(16)
        self._guest = guest
        self._uid = uid
        self._path = directory / self.token
        self._open: set[Wire] = set()
        self._lock = threading.Lock()
        self._closed = False
        directory.mkdir(parents=True, mode=0o700, exist_ok=True)
        self._listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._listener.bind(str(self._path))
        self._path.chmod(0o600)
        self._listener.listen()
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                sock, _ = self._listener.accept()
            except OSError:
                return
            threading.Thread(target=self._carry, args=(sock,), daemon=True).start()

    def _carry(self, sock: socket.socket) -> None:
        near = Wire(sock)
        try:
            far = self._guest.open("connect_screen", uid=self._uid)
        except GuestLostError:
            near.close()
            return
        try:
            self._guest.answer(far, "connect_screen")
        except (GuestLostError, GuestRefusedError) as exc:
            log.warning("a screen connection was not made: %s", exc)
            near.close()
            far.close()
            return
        far.sock.settimeout(None)
        with self._lock:
            if not self._closed:
                self._open |= {near, far}
        back = threading.Thread(target=self._copy, args=(far, near), daemon=True)
        back.start()
        self._copy(near, far)
        back.join()
        with self._lock:
            self._open -= {near, far}

    def _copy(self, source: Wire, sink: Wire) -> None:
        """Carry one direction; its end closes both."""
        with contextlib.suppress(OSError, ValueError):
            while not self._closed and (data := source.read_some()):
                sink.sock.sendall(data)
        source.close()
        sink.close()

    def close(self) -> None:
        """No new connection, and the open ones end."""
        with self._lock:
            self._closed = True
            wires = list(self._open)
        with contextlib.suppress(OSError):
            self._listener.shutdown(socket.SHUT_RDWR)
        self._listener.close()
        self._path.unlink(missing_ok=True)
        for wire in wires:
            wire.close()


class Screens:
    """Every open screen, by user. `_changing` is held for a whole opening or closing, so the limit
    holds; `_lock` guards the register and is never held while the guest is asked: one user's
    session that is slow to open must not hold up another's lease, or its log-off.
    """

    def __init__(self, directory: Path, guest: Guest, limit: Callable[[], int],
                 clock: Callable[[], float]) -> None:
        self._directory = directory
        self._guest = guest
        self._limit = limit
        self._clock = clock
        self._changing = threading.Lock()
        self._lock = threading.Lock()
        self._open: dict[str, Screen] = {}

    def _opened(self, name: str, uid: int) -> bool:
        """Have the guest open the user's screen when it is not; whether that made a new one."""
        with self._lock:
            known = self._open.get(name)
        if known is None:
            self._make_room()
        try:
            started = self._guest.ask("start_screen", uid=uid)["started"]
        except GuestRefusedError as exc:
            if known is not None:
                self._drop(known, "the screen ended by itself")
            raise RefusalError("refused", f"the screen of {name} did not start: {exc}") from None
        return started or known is None

    def _make_room(self) -> None:
        """Close unused screens until one more may open."""
        limit = self._limit()
        while True:
            with self._lock:
                if len(self._open) < limit:
                    return
                unused = [s for s in self._open.values() if not s.users]
                if not unused:
                    raise RefusalError("busy", f"all {limit} screens are in use: "
                                               f"{', '.join(sorted(self._open))}")
            self._close(min(unused, key=lambda s: s.last_used), "another screen needed its place")

    def use(self, name: str, uid: int, lease: Lease) -> Screen:
        """The user's screen, opened when it is not, or no longer, and kept for `lease` until
        `done`; one that a command opens is its run's from then on. The longest unused other one
        gives way when there are too many. `busy` when every other one is in use.
        """
        with self._changing:
            anew = self._opened(name, uid)
            with self._lock:
                known = self._open.get(name)
                # A user is logged off, its screen forgotten, only after its leases are over.
                late = lease.over.is_set()
                if not late:
                    screen = known if known is not None and not anew else self._register(name, uid)
                    for holder in (lease, lease.parent):
                        if holder is not None and not holder.over.is_set():
                            screen.users[holder.id] = holder
            if late and known is None:
                self._stop(name, uid)       # nobody would count it
            elif not late and known is not None and screen is not known:
                self._retire(known, "the screen ended by itself")
            lease.refuse_if_over()
            return screen

    def _register(self, name: str, uid: int) -> Screen:
        """The user's new screen, in the place of one that ended by itself, whose holders but the
        viewers go on with it. Caller holds the lock.
        """
        now = self._clock()
        screen = Screen(name, uid, now, now, Door(self._directory, self._guest, uid))
        if (known := self._open.get(name)) is not None:
            screen.users = {i: used for i, used in known.users.items() if used.kind != "viewer"}
        self._open[name] = screen
        return screen

    def done(self, name: str, lease: Lease) -> None:
        with self._lock:
            screen = self._open.get(name)
            if screen and screen.users.pop(lease.id, None):
                screen.last_used = self._clock()

    def end(self, name: str) -> bool:
        """Close the user's screen on the operator's word; False when none is open."""
        with self._changing:
            with self._lock:
                screen = self._open.get(name)
            if screen is None:
                return False
            self._close(screen, "the operator ended this screen")
            return True

    def _close(self, screen: Screen, why: str) -> None:
        self._drop(screen, why)
        self._stop(screen.name, screen.uid)

    def _stop(self, name: str, uid: int) -> None:
        try:
            self._guest.ask("stop_screen", uid=uid)
        except GuestRefusedError as exc:
            log.warning("the screen of %s: %s", name, exc)

    def _drop(self, screen: Screen, why: str) -> None:
        """Take it out of the register; no effect on one that is out already."""
        with self._lock:
            if self._open.get(screen.name) is not screen:
                return
            del self._open[screen.name]
        self._retire(screen, why)

    @staticmethod
    def _retire(screen: Screen, why: str) -> None:
        """End what leads to a screen that is out of the register, its viewers with it."""
        screen.door.close()
        for lease in list(screen.users.values()):
            if lease.kind == "viewer":
                lease.end("screen_ended", why)

    def forget(self, name: str) -> None:
        """The user is being logged off, which ends the screen's programs with all others."""
        with self._lock:
            screen = self._open.get(name)
        if screen is not None:
            self._drop(screen, "the user was logged off")

    def describe(self) -> dict[str, dict]:
        """Every open screen's row, by user."""
        return {name: {"token": s.door.token, "since": s.since, "in_use": bool(s.users)}
                for name, s in list(self._open.items())}
