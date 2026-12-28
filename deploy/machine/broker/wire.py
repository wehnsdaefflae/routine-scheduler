"""One connection of the machine's protocol: a JSON object per line, and the refusal every side of
it answers with.
"""

from __future__ import annotations

import contextlib
import json
import socket
import threading

#: The longest line either side may send. A command's jail and environment travel in one.
LINE_MAX = 8 * 1024 * 1024


class RefusalError(Exception):
    """A request that is not done: its code and message go to the caller as they are. `effects`
    is "unknown" when the command may have done part of its work.
    """

    def __init__(self, code: str, message: str, effects: str = "none") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.effects = effects

    def reply(self) -> dict:
        return {"error": {"code": self.code, "message": self.message, "effects": self.effects}}


def _mapping(message: object) -> dict:
    if not isinstance(message, dict):
        raise RefusalError("bad_request", "a message is not a JSON object")
    return message


class Wire:
    """A connected stream socket. Many threads may send, one reads."""

    def __init__(self, sock: socket.socket) -> None:
        self.sock = sock
        self._unread = bytearray()
        self._sending = threading.Lock()

    def send(self, message: dict) -> None:
        """Send one object; OSError when the other side is gone."""
        line = json.dumps(message, separators=(",", ":")).encode() + b"\n"
        with self._sending:
            self.sock.sendall(line)

    def recv(self) -> dict | None:
        """The next object, or None at the end of the stream, a line cut short included."""
        line = self._line(LINE_MAX)
        if line is None:
            return None
        try:
            message = json.loads(line)
        except ValueError as exc:
            raise RefusalError("bad_request", f"a message is not JSON: {exc}") from None
        return _mapping(message)

    def _line(self, limit: int) -> bytes | None:
        """The next whole line with its newline. The socket is read directly, not through a file
        object, which would keep it open after `close` for as long as anybody holds this.
        """
        looked = 0
        while (end := self._unread.find(b"\n", looked)) < 0:
            looked = len(self._unread)
            if looked > limit:
                raise RefusalError("bad_request", f"a message is longer than {limit} bytes")
            data = self.sock.recv(65536)
            if not data:
                return None
            self._unread += data
        line = bytes(self._unread[:end + 1])
        del self._unread[:end + 1]
        return line

    def read_line(self) -> bytes:
        """One short line outside the protocol, a handshake; b"" when the stream ends first."""
        return self._line(256) or b""

    def read_some(self) -> bytes:
        """Raw bytes as they come, once the connection has left the protocol; b"" at the end."""
        if self._unread:
            data = bytes(self._unread)
            self._unread.clear()
            return data
        return self.sock.recv(65536)

    def close(self) -> None:
        """End the connection now, also for a thread that is blocked reading or sending."""
        with contextlib.suppress(OSError):
            self.sock.shutdown(socket.SHUT_RDWR)
        self.sock.close()


def fields(message: object, required: dict[str, type | tuple[type, ...]]) -> dict:
    """`message` when it holds exactly the `required` fields with their types; refused otherwise.
    A boolean is no number here.
    """
    message = _mapping(message)
    if unknown := sorted(set(message) - set(required)):
        raise RefusalError("bad_request", f"unknown field(s): {', '.join(unknown)}")
    if missing := sorted(set(required) - set(message)):
        raise RefusalError("bad_request", f"missing field(s): {', '.join(missing)}")
    for name, kinds in required.items():
        value = message[name]
        allowed = kinds if isinstance(kinds, tuple) else (kinds,)
        if not isinstance(value, allowed) or (isinstance(value, bool) and bool not in allowed):
            raise RefusalError("bad_request", f"field {name!r} has the wrong type")
    return message
