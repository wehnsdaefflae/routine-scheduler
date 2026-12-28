"""The broker's protocol on one connection: JSON lines in both directions, and refusals."""
from __future__ import annotations

import json
import math
import os
import socket
import threading
from collections.abc import Callable, Mapping
from typing import Any

#: The longest line either side may send, its newline included.
LINE_MAX = 8 * 1024 * 1024
_CHUNK = 64 * 1024

Message = dict[str, Any]


class RefusedError(Exception):
    """A request that is understood and not done; its words are written for a person."""

    def as_message(self) -> Message:
        return {"error": {"code": "refused", "message": str(self)}}


class Channel:
    """One connection. One thread reads; any thread may send, a message at a time."""

    def __init__(self, sock: socket.socket) -> None:
        self.sock = sock
        #: The longest line taken from the other side; a door for users sets a smaller one.
        self.line_max = LINE_MAX
        self._pending = b""
        self._sending = threading.Lock()

    def read(self) -> Message | None:
        """The next message, or None when the other side has closed."""
        while (end := self._pending.find(b"\n")) < 0:
            if len(self._pending) >= self.line_max:
                raise RefusedError(f"a message is longer than {self.line_max} bytes")
            chunk = self.sock.recv(_CHUNK)
            if not chunk:
                return None
            self._pending += chunk
        line, self._pending = self._pending[:end], self._pending[end + 1:]
        try:
            message = json.loads(line)
        except (ValueError, RecursionError):
            raise RefusedError("a message is not JSON") from None
        if not isinstance(message, dict):
            raise RefusedError("a message is not a JSON object")
        return message

    def rest(self) -> bytes:
        """What arrived behind the last message; the connection carries raw bytes from here on."""
        rest, self._pending = self._pending, b""
        return rest

    def send(self, message: Message) -> None:
        data = json.dumps(message, separators=(",", ":")).encode() + b"\n"
        with self._sending:
            self.sock.sendall(data)


def _text(value: object) -> bool:
    """A string the kernel can be given, the surrogates of a name that is no UTF-8 included."""
    try:
        return isinstance(value, str) and b"\0" not in os.fsencode(value)
    except UnicodeEncodeError:
        return False


def _path(value: object) -> bool:
    return (isinstance(value, str) and _text(value) and value.startswith("/")
            and not {"", ".", ".."} & set(value.split("/")[1:]))


def _integer(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _time(value: object) -> bool:
    return (isinstance(value, float) or _integer(value)) and 0 < value < math.inf  # type: ignore[operator]


#: What a field may hold, by the name of its kind.
KINDS: dict[str, Callable[[Any], bool]] = {
    "integer": _integer,
    "boolean": lambda v: isinstance(v, bool),
    "time in seconds since 1970": _time,
    "string": _text,
    "absolute path": _path,
    "working directory": lambda v: v == "/" or _path(v),
    "list of words": lambda v: isinstance(v, list) and bool(v) and all(map(_text, v)),
    "list of absolute paths": lambda v: isinstance(v, list) and all(map(_path, v)),
    "environment": lambda v: isinstance(v, dict) and all(
        _text(k) and k and "=" not in k and _text(held) for k, held in v.items()),
    "object": lambda v: isinstance(v, dict),
}


def fields(request: Mapping[str, Any], shape: Mapping[str, str]) -> Message:
    """The request without its `op`, once it has exactly the fields of `shape`, each holding what
    `KINDS` says of its kind.
    """
    given = {k: v for k, v in request.items() if k != "op"}
    if unknown := sorted(set(given) - set(shape)):
        raise RefusedError(f"unknown field: {', '.join(unknown)}")
    for name, kind in shape.items():
        if name not in given:
            raise RefusedError(f"missing field: {name}")
        if not KINDS[kind](given[name]):
            raise RefusedError(f"field {name} is no valid {kind}")
    return given
