"""The supervisor's two doors: the broker's, over vsock, and the screens', at which a user's
commands ask for a folder to be shown.

One request per connection and a thread for each. On the broker's door only the host is served: a
program in the guest can open a vsock connection too, and this one runs anything as anybody.
"""
from __future__ import annotations

import errno
import socket
import struct
import sys
import threading
import time
import traceback
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path

from . import commands, screens
from .links import KINDS
from .users import User, Users
from .wire import Channel, Message, RefusedError, fields

PROTOCOL = 1
VSOCK_PORT = 7000
#: The host's vsock context id, which the kernel assigns to nobody else.
HOST_CID = 2
#: How many connections one user may hold at the screens' door, and how long each may say nothing:
#: whoever fills the supervisor's descriptors would end the machine for everybody.
DOOR_CONNECTIONS = 4
DOOR_IDLE_S = 10.0
#: The longest request there: a path and a name. A user's requests are read into the supervisor's
#: memory, which no limit of the user's covers.
DOOR_LINE_MAX = 32 * 1024
#: Reasons for which one connection was not accepted while the door itself is sound.
_PASSING = {errno.ECONNABORTED, errno.EMFILE, errno.ENFILE, errno.ENOBUFS, errno.ENOMEM}
#: Handles one connection.
Handler = Callable[[Channel], None]
#: Handles one request; None when it has answered by itself.
Operation = Callable[[Users, Message, Channel], Message | None]


def _hello(users: Users, _request: Message, _channel: Channel) -> Message:
    if why := users.system.why_not_ready():
        raise RefusedError(why)
    return {"protocol": PROTOCOL}


def _set_clock(users: Users, request: Message, _channel: Channel) -> Message:
    users.system.set_clock(float(request["time"]))
    return {}


def _login(users: Users, request: Message, _channel: Channel) -> Message:
    if "/" in request["disk"]:
        raise RefusedError(f"{request['disk']!r} is not the name of a disk")
    users.login(request["uid"], request["user"], request["home"],
                f"/dev/disk/by-id/virtio-{request['disk']}",
                {kind: request[kind] for kind in KINDS})
    return {}


def _mount_tree(users: Users, request: Message, _channel: Channel) -> Message:
    users.get(request["uid"]).mount_tree(request["tag"], request["paths"])
    return {}


def _update_tree(users: Users, request: Message, _channel: Channel) -> Message:
    users.get(request["uid"]).update_tree(request["paths"])
    return {}


def _end_user(users: Users, request: Message, _channel: Channel) -> Message:
    users.get(request["uid"]).end()
    return {}


def _unmount_tree(users: Users, request: Message, _channel: Channel) -> Message:
    users.get(request["uid"]).unmount_tree()
    return {}


def _logoff(users: Users, request: Message, _channel: Channel) -> Message:
    users.logoff(request["uid"])
    return {}


def _start_screen(users: Users, request: Message, _channel: Channel) -> Message:
    return {"started": screens.start(users.get(request["uid"]))}


def _stop_screen(users: Users, request: Message, _channel: Channel) -> Message:
    screens.stop(users.get(request["uid"]))
    return {}


def _connect_screen(users: Users, request: Message, channel: Channel) -> None:
    screens.connect(users.get(request["uid"]), channel)


def _run(users: Users, request: Message, channel: Channel) -> None:
    commands.run(users.get(request["uid"]), request, channel)


_UID = {"uid": "integer"}
_PATHS = "list of absolute paths"
OPERATIONS: dict[str, tuple[dict[str, str], Operation]] = {
    "hello": ({}, _hello),
    "set_clock": ({"time": "time in seconds since 1970"}, _set_clock),
    "login": ({**_UID, "user": "string", "home": "absolute path", "disk": "string",
              **dict.fromkeys(KINDS, "string")}, _login),
    "mount_tree": ({**_UID, "tag": "string", "paths": _PATHS}, _mount_tree),
    "update_tree": ({**_UID, "paths": _PATHS}, _update_tree),
    "end_user": (_UID, _end_user),
    "unmount_tree": (_UID, _unmount_tree),
    "logoff": (_UID, _logoff),
    "start_screen": (_UID, _start_screen),
    "stop_screen": (_UID, _stop_screen),
    "connect_screen": (_UID, _connect_screen),
    "run": ({**_UID, "argv": "list of words", "cwd": "working directory", "env": "environment",
             "spec": "object"}, _run),
}


def answer_broker(users: Users) -> Handler:
    """The broker's door: every operation of deploy/machine/PROTOCOL.md."""
    def handle(channel: Channel) -> None:
        request = channel.read()
        if request is None:
            return
        name = request.get("op")
        if not isinstance(name, str) or name not in OPERATIONS:
            raise RefusedError(f"no such operation: {name!r}")
        shape, operation = OPERATIONS[name]
        reply = operation(users, fields(request, shape), channel)
        if reply is not None:
            channel.send({"ok": True, **reply})
    return handle


def answer_screen(users: Users) -> Handler:
    """The screens' door: the caller's uid says whose screen it is about."""
    held: Counter[int] = Counter()
    counting = threading.Lock()

    def handle(channel: Channel) -> None:
        user = users.get(_peer_uid(channel.sock))
        with counting:
            if held[user.uid] >= DOOR_CONNECTIONS:
                raise RefusedError(f"{DOOR_CONNECTIONS} requests of this user are open already")
            held[user.uid] += 1
        try:
            channel.sock.settimeout(DOOR_IDLE_S)
            channel.line_max = DOOR_LINE_MAX
            answer(user, channel)
        finally:
            with counting:
                held[user.uid] -= 1

    def answer(user: User, channel: Channel) -> None:
        request = channel.read()
        if request is None:
            return
        with user.changing.at_once():
            reply = change(screens.current(user), request)
        channel.send({"ok": True, **reply})     # after its turn, or the next request meets it

    def change(screen: screens.Screen, request: Message) -> Message:
        op = request.get("op")
        if op == "show":
            asked = fields(request, {"path": "absolute path", "rw": "boolean", "name": "string"})
            return asdict(screen.show(asked["path"], rw=asked["rw"], wanted=asked["name"]))
        if op == "hide":
            screen.hide(fields(request, {"name": "string"})["name"])
        elif op == "shown":
            fields(request, {})
        else:
            raise RefusedError(f"no such operation: {op!r}")
        return {"shares": screen.shown()}
    return handle


def _peer_uid(sock: socket.socket) -> int:
    """Whose process is at the other end of a Unix socket, by the kernel's word."""
    size = struct.calcsize("3i")
    _pid, uid, _gid = struct.unpack(
        "3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, size))
    return int(uid)


def listen_vsock(port: int = VSOCK_PORT) -> socket.socket:
    sock = socket.socket(socket.AF_VSOCK, socket.SOCK_STREAM)
    sock.bind((socket.VMADDR_CID_ANY, port))
    sock.listen(64)
    return sock


def listen_unix(path: Path, mode: int) -> socket.socket:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.bind(str(path))
    path.chmod(mode)
    sock.listen(64)
    return sock


def from_host(address: object) -> bool:
    """Whether a connection's address is the host's: a vsock peer is `(context id, port)`."""
    return isinstance(address, tuple) and address[0] == HOST_CID


def serve(listener: socket.socket, handle: Handler, *,
          admits: Callable[[object], bool] = lambda _address: True) -> None:
    """Accept connections until the listener is closed."""
    while True:
        try:
            sock, address = listener.accept()
        except OSError as exc:
            if exc.errno not in _PASSING:
                return
            time.sleep(0.1)
            continue
        if not admits(address):
            sock.close()
            continue
        try:
            threading.Thread(target=_connection, args=(sock, handle), daemon=True).start()
        except RuntimeError:            # no thread to be had right now
            sock.close()


def _connection(sock: socket.socket, handle: Handler) -> None:
    """Handle one connection. Whatever goes wrong is told to the caller and ends here."""
    channel = Channel(sock)
    try:
        try:
            handle(channel)
        except RefusedError as exc:
            channel.send(exc.as_message())
        except OSError as exc:
            channel.send(RefusedError(f"the guest failed: {exc}").as_message())
        except Exception as exc:
            traceback.print_exc(file=sys.stderr)
            channel.send(RefusedError(f"the guest failed: {type(exc).__name__}: {exc}"
                                      ).as_message())
    except OSError:
        pass                        # the caller is gone
    finally:
        try:
            sock.shutdown(socket.SHUT_RDWR)     # wakes a thread that still reads
        except OSError:
            pass
        sock.close()
