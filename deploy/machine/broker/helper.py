"""The container's only root process and the broker's way to it: staging a user's folders, and the
network filter. It answers five narrow requests from the operator's uid and judges each itself, so
the broker, which strangers' requests reach, needs no privilege.
"""

from __future__ import annotations

import collections
import os
import socket
import socketserver
import struct
import subprocess
import threading
import time
from collections.abc import Callable, Iterable
from pathlib import Path

from . import links
from .config import Environment, is_host
from .forwarders import Forwarders
from .stage import Judge, Stage, remove_leftover
from .tree import Entry, parse
from .wire import RefusalError, Wire, fields

#: How long the broker waits for the helper: a folder on a dead network mount hangs its open.
REPLY_S = 30
#: How long the helper may take to its first answer: it makes the links first.
START_S = 15


def socket_path(runtime: Path) -> Path:
    return runtime / "helper.sock"


def stage_path(runtime: Path, uid: int) -> Path:
    return runtime / "stage" / str(uid)


class HelperServer(socketserver.ThreadingUnixStreamServer):
    """The root side. One user's requests are carried out in order, different users' beside each
    other.
    """

    daemon_threads = True

    def __init__(self, env: Environment, caller_uid: int,
                 forwarders: Forwarders, apply=links.apply,
                 take_blocked: Callable[[], Iterable[dict]] = links.take_blocked) -> None:
        self.env = env
        self.caller_uid = caller_uid
        self.apply = apply
        self.forwarders = forwarders
        self.take_blocked = take_blocked
        self.judge = Judge(env.share_roots, env.run_homes, env.system_shares,
                           (env.control, env.state))
        self.stages: dict[int, Stage] = {}
        self.locks: dict[int, threading.Lock] = collections.defaultdict(threading.Lock)
        path = socket_path(env.runtime)
        path.unlink(missing_ok=True)
        super().__init__(str(path), _Request)
        os.chown(path, caller_uid, -1)
        path.chmod(0o600)

    def answer(self, message: dict) -> dict:
        """Carry out one request; RefusalError with the reason when it is not done."""
        op = message.get("op")
        if op == "firewall":
            row = fields(message, {"op": str, "mode": str, "addresses": list, "names": list})
            for name in row["names"]:
                if not isinstance(name, str) or not is_host(name):
                    raise RefusalError("refused", f"{name!r} is no host name")
            try:
                self.apply(row["mode"], row["addresses"])
                self.forwarders.follow(row["mode"], row["names"])
            except (OSError, ValueError) as exc:
                raise RefusalError("refused", f"the network rule was not applied: {exc}") from None
            return {"ok": True}
        if op == "blocked":
            fields(message, {"op": str})
            try:
                return {"ok": True,
                        "blocked": [*self.take_blocked(), *self.forwarders.take_refused()]}
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                raise RefusalError("refused", "what the network rule blocked cannot be read: "
                                              f"{exc}") from None
        shapes: dict = {"bind": {"entries": list}, "unbind": {"paths": list}, "unstage": {}}
        if op not in shapes:
            raise RefusalError("bad_request", f"no such request: {op!r}")
        row = fields(message, {"op": str, "uid": int, **shapes[op]})
        uid = row["uid"]
        with self.locks[uid]:
            stage = self.stages.get(uid)
            if op == "bind":
                if stage is None:
                    stage = self.stages[uid] = Stage(stage_path(self.env.runtime, uid), self.judge)
                return {"ok": True, "skipped": stage.bind(parse(row["entries"]))}
            if stage is not None and op == "unbind":
                stage.unbind(map(str, row["paths"]))
            elif stage is not None:
                stage.close()
                del self.stages[uid]
            return {"ok": True}


class _Request(socketserver.BaseRequestHandler):
    server: HelperServer

    def handle(self) -> None:
        wire = Wire(self.request)
        try:
            message = wire.recv()       # before any refusal: a caller still sending reads none
            peer = self.request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
            if struct.unpack("3i", peer)[1] != self.server.caller_uid:
                raise RefusalError("unauthorised", "the helper answers the broker alone")
            if message is not None:
                wire.send(self.server.answer(message))
        except RefusalError as exc:
            wire.send(exc.reply())
        except OSError as exc:
            wire.send(RefusalError("refused", f"the root helper failed: {exc}").reply())


def serve(env: Environment, user: str, caller_uid: int) -> None:
    """Make the links, then answer until the container stops. Without the DNS forwarders the guest
    resolves nothing, so the end of one ends the helper.
    """
    stages = env.runtime / "stage"
    stages.mkdir(mode=0o755, parents=True, exist_ok=True)
    for leftover in stages.iterdir():
        remove_leftover(leftover)
    links.bring_up(user)
    forwarders = Forwarders()
    forwarders.start()
    server = HelperServer(env, caller_uid, forwarders)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    raise SystemExit(forwarders.wait())


class Helper:
    """The broker's side: each call is one request, and raises RefusalError when it is not done."""

    def __init__(self, runtime: Path) -> None:
        self._runtime = runtime

    def stage_dir(self, uid: int) -> Path:
        return stage_path(self._runtime, uid)

    def bind(self, uid: int, entries: Iterable[Entry]) -> list[str]:
        """Stage `entries`; the optional ones that do not exist."""
        rows = [{"path": e.path, "mode": e.mode, "optional": e.optional} for e in entries]
        return self._ask({"op": "bind", "uid": uid, "entries": rows})["skipped"]

    def unbind(self, uid: int, paths: Iterable[str]) -> None:
        self._ask({"op": "unbind", "uid": uid, "paths": list(paths)})

    def unstage(self, uid: int) -> None:
        self._ask({"op": "unstage", "uid": uid})

    def firewall(self, mode: str, addresses: Iterable[str], names: Iterable[str]) -> None:
        self._ask({"op": "firewall", "mode": mode, "addresses": list(addresses),
                   "names": list(names)})

    def blocked(self) -> list[dict]:
        """What the network rule kept from whom since this was last asked."""
        return self._ask({"op": "blocked"})["blocked"]

    def _connect(self, sock: socket.socket) -> None:
        """Reach the helper, which starts beside the broker and makes the links before it listens.
        One that ended is not waited for in vain: the container ends with it.
        """
        deadline = time.monotonic() + START_S
        while True:
            try:
                sock.connect(str(socket_path(self._runtime)))
                return
            except (FileNotFoundError, ConnectionRefusedError):
                if time.monotonic() > deadline:
                    raise
            time.sleep(0.1)

    def _ask(self, message: dict) -> dict:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(REPLY_S)
        wire = Wire(sock)
        try:
            self._connect(sock)
            wire.send(message)
            reply = wire.recv()
        except OSError as exc:
            raise RefusalError("refused", "the container's root helper does not answer: "
                                          f"{exc}") from None
        finally:
            wire.close()
        if reply is None:
            raise RefusalError("refused", "the container's root helper gave no answer")
        if "error" in reply:
            raise RefusalError("refused", str(reply["error"].get("message", "")))
        return reply
