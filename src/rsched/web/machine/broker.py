"""The console's side of the machine's protocol (deploy/machine/PROTOCOL.md): one connection to the
broker per request, authorised by the key file, and a lease that lasts as long as its connection.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from dataclasses import dataclass

from rsched.sandbox.machine.client import LINE_MAX, PROTOCOL, control_dir

log = logging.getLogger("rsched.web.machine")

#: How long an answer may take. The state is answered from memory; a power-off logs everybody off
#: first; ending a screen may wait for another one's start; opening one may wait for the host's
#: memory, a clean boot and its user's log-in.
STATE_TIMEOUT_S = 5.0
END_TIMEOUT_S = 190.0
POWER_OFF_TIMEOUT_S = 180.0
OPEN_TIMEOUT_S = 480.0


class BrokerError(Exception):
    """The broker refused, or did not answer. `code` is the protocol's, "" for no answer."""

    def __init__(self, message: str, code: str = "") -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class User:
    """A user of the machine: the root run's home and its directory name."""

    home: str
    slug: str

    @classmethod
    def named(cls, name: str) -> User:
        """The user the broker writes as `<home>/<slug>`."""
        home, _, slug = name.partition("/")
        return cls(home, slug)

    def __str__(self) -> str:
        return f"{self.home}/{self.slug}"

    def wire(self) -> dict[str, str]:
        return {"home": self.home, "slug": self.slug}


class Connection:
    """One open connection; closing it gives back whatever it holds."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._reader = reader
        self._writer = writer

    async def answer(self) -> dict:
        """The next message that is not about waiting; BrokerError for a refusal or an end."""
        while True:
            message = await self.next()
            if message is None:
                raise BrokerError("the machine's broker closed the connection without an answer")
            if "waiting" in message:
                continue
            if isinstance(error := message.get("error"), dict):
                raise BrokerError(str(error.get("message") or "refused"),
                                  str(error.get("code") or "refused"))
            return message

    async def next(self) -> dict | None:
        """The next message, None at the end of the connection."""
        try:
            line = await self._reader.readline()
        except (OSError, ValueError) as exc:        # ValueError: a line past the limit
            raise BrokerError(f"the machine's broker broke off: {exc}") from exc
        if not line.endswith(b"\n"):
            return None
        try:
            message = json.loads(line)
        except ValueError as exc:
            raise BrokerError(f"the machine's broker sent no JSON: {exc}") from exc
        if not isinstance(message, dict):
            raise BrokerError("the machine's broker sent something that is no message")
        return message

    async def close(self) -> None:
        self._writer.close()
        with contextlib.suppress(OSError):
            await self._writer.wait_closed()


async def connect(op: str, **fields: object) -> Connection:
    """Open a connection and send its one request."""
    control = control_dir()
    try:
        key = (control / "key").read_text(encoding="ascii").strip()
        reader, writer = await asyncio.open_unix_connection(str(control / "broker.sock"),
                                                            limit=LINE_MAX)
    except FileNotFoundError as exc:
        raise BrokerError("the machine's broker cannot be reached: it is not running on this host "
                          f"(there is no {exc.filename or control / 'broker.sock'})") from exc
    except (OSError, ValueError) as exc:
        raise BrokerError(f"the machine's broker cannot be reached: {exc}") from exc
    request = {"op": op, "protocol": PROTOCOL, **fields}
    connection = Connection(reader, writer)
    try:
        writer.write(f"{key}\n{json.dumps(request)}\n".encode())
        await writer.drain()
    except OSError as exc:
        await connection.close()
        raise BrokerError(f"the machine's broker broke off: {exc}") from exc
    return connection


async def ask(op: str, *, timeout_s: float, **fields: object) -> dict:
    """One request that holds nothing, and its answer."""
    connection, answer = await _within(op, timeout_s, fields)
    await connection.close()
    return answer


async def forget(user: User) -> str:
    """Delete the machine's user of a directory that is being deleted, home disk included; "" when
    nothing of it is left, else why its home was kept. Raises BrokerError while the user is logged
    in. An instance whose broker never ran has no users.
    """
    if not (control_dir() / "key").exists():
        return ""
    try:
        await ask("forget_user", timeout_s=END_TIMEOUT_S, user=user.wire())
    except BrokerError as exc:
        if exc.code == "busy":
            raise
        log.warning("the home of %s in the machine is kept: %s", user, exc)
        return str(exc)
    return ""


async def hold(op: str, *, timeout_s: float, **fields: object) -> tuple[Connection, dict]:
    """A request whose connection IS the lease: the caller closes it to give the lease back."""
    return await _within(op, timeout_s, fields)


async def _within(op: str, timeout_s: float, fields: dict) -> tuple[Connection, dict]:
    connection: Connection | None = None
    try:
        async with asyncio.timeout(timeout_s):
            connection = await connect(op, **fields)
            return connection, await connection.answer()
    except BaseException as exc:
        # also when the caller is cancelled: a connection left open would hold the machine awake
        if connection is not None:
            await connection.close()
        if isinstance(exc, TimeoutError):
            raise BrokerError(f"the machine's broker did not answer within {timeout_s:.0f} s"
                              ) from None
        raise
