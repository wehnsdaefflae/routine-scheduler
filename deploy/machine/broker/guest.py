"""The broker's way to the guest's root supervisor: one request per connection over the vsock
socket the hypervisor keeps. A guest that breaks off or stays silent is lost, which is another
thing than one that refuses.
"""

from __future__ import annotations

import socket
from pathlib import Path

from .wire import RefusalError, Wire

PORT = 7000
PROTOCOL = 1
#: How long the supervisor gets, by request. Longer than it takes to refuse at worst, or one user's
#: stuck disk or process would end the machine for everybody (tests/deploy/test_machine_limits.py).
TIMEOUT_S = {"hello": 5, "mount_tree": 30, "unmount_tree": 30,
             **dict.fromkeys(("login", "update_tree", "end_user", "logoff", "start_screen",
                              "stop_screen"), 90)}
DEFAULT_TIMEOUT_S = 20


class GuestLostError(Exception):
    """The supervisor cannot be reached or did not answer: nothing is known about the guest. `sent`
    says whether the request may have reached it.
    """

    def __init__(self, message: str, *, sent: bool = False) -> None:
        super().__init__(message)
        self.sent = sent


class GuestRefusedError(Exception):
    """The supervisor answered that it did not do the request, and why."""


class Guest:
    """The supervisor behind one vsock socket."""

    def __init__(self, vsock: Path) -> None:
        self._vsock = vsock

    def ask(self, op: str, **request: object) -> dict:
        """Its answer to one request."""
        wire = self.open(op, **request)
        try:
            return self.answer(wire, op)
        finally:
            wire.close()

    def open(self, op: str, **request: object) -> Wire:
        """The connection on which `op` was just sent, for one whose answer is a stream."""
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(TIMEOUT_S.get(op, DEFAULT_TIMEOUT_S))
        wire = Wire(sock)
        sent = False
        try:
            sock.connect(str(self._vsock))
            sock.sendall(f"CONNECT {PORT}\n".encode())
            if not wire.read_line().startswith(b"OK "):
                raise GuestLostError(f"{op}: the guest's supervisor does not listen")
            sent = True
            wire.send({"op": op, **request})
        except OSError as exc:
            wire.close()
            raise GuestLostError(f"{op}: {exc}", sent=sent) from None
        except GuestLostError:
            wire.close()
            raise
        return wire

    @staticmethod
    def answer(wire: Wire, op: str) -> dict:
        """The next message on `wire`."""
        try:
            reply = wire.recv()
        except (OSError, RefusalError) as exc:
            raise GuestLostError(f"{op}: {exc or 'no answer in time'}") from None
        if reply is None:
            raise GuestLostError(f"{op}: the guest closed the connection")
        if "error" in reply:
            raise GuestRefusedError(f"{op}: {reply['error'].get('message', '')}")
        return reply
