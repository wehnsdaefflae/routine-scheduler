"""The broker's door: one connection, one request, from a caller that holds the key.

The socket's mode keeps nobody out: every jailed command runs as the operator's user too, and the
jail has no rule for connecting. So a caller shows the key first, and until then it costs little.

A connection that asks for a lease is watched while it is open: its end is the lease's end, which is
how a caller that was killed gives back what it held.
"""

from __future__ import annotations

import contextlib
import hmac
import logging
import re
import secrets
import socketserver
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Self

from .calls import Call
from .config import write_private
from .engineenv import EngineEnv
from .guest import GuestLostError
from .leases import HUNG_UP, Lease
from .lifecycle import Machine
from .network import Network
from .screens import Screens
from .sessions import Sessions
from .tree import parse
from .users import User
from .wire import RefusalError, Wire, fields

log = logging.getLogger("machine.broker")

PROTOCOL = 1
#: How often a caller that has no answer yet is told that it still waits: one that hears nothing for
#: some minutes takes the broker for gone, and a start may take longer.
WAITING_EVERY_S = 30.0
#: How many connections may be open that have not shown the key. One more ends the oldest: who has
#: the key sends it at once.
STRANGERS_MAX = 64
_KEY = re.compile(r"[0-9a-f]{64}")
_SHAPES: dict[str, dict] = {
    "run": {"user": dict, "run_id": str, "screen": bool, "tree": list},
    "call": {"user": dict, "lease": (str, type(None)), "argv": list, "cwd": str, "env": dict,
             "spec": dict, "screen": bool, "tree": list},
    "viewer": {"user": dict},
    "state": {}, "power_off": {},
    "end_screen": {"user": dict}, "forget_user": {"user": dict},
}


def ensure_key(path: Path) -> str:
    """The callers' key, made on the first start. One that is damaged is not replaced: every caller
    would be locked out without a word.
    """
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    if not path.exists():
        write_private(path, secrets.token_hex(32) + "\n")
    key = path.read_text(encoding="ascii").strip()
    if not _KEY.fullmatch(key):
        raise RefusalError("refused", f"{path} does not hold a key; remove it to have a new one "
                                      "made")
    return key


class _Waiting:
    """What a caller hears until its answer: why it waits, said again and again. Nothing after
    `over`, which comes before the answer.
    """

    def __init__(self, wire: Wire) -> None:
        self._wire = wire
        self._why = "the machine is being prepared"
        self._done = False
        self._changed = threading.Condition()

    def __enter__(self) -> Self:
        threading.Thread(target=self._repeat, daemon=True).start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.over()

    def say(self, why: str) -> None:
        self._why = why
        self._wire.send({"waiting": why})

    def over(self) -> None:
        with self._changed:
            self._done = True
            self._changed.notify_all()

    def _repeat(self) -> None:
        with self._changed, contextlib.suppress(OSError):
            while not self._changed.wait_for(lambda: self._done, WAITING_EVERY_S):
                self.say(self._why)


class Broker:
    """Everything a request can reach."""

    def __init__(self, machine: Machine, sessions: Sessions, screens: Screens, network: Network,
                 engine_env: EngineEnv, clock: Callable[[], float]) -> None:
        self.machine = machine
        self.sessions = sessions
        self.screens = screens
        self.network = network
        self.engine_env = engine_env
        self.clock = clock

    # -- leases ------------------------------------------------------------------------------

    def hold(self, lease: Lease, waiting: _Waiting, work: Callable[[Lease, int], None]) -> None:
        """Have the machine running and the lease's user logged in while `work` is done, and take
        both back afterwards, however it ended.
        """
        self.network.refresh()
        self.machine.acquire(lease, waiting.say)
        try:
            if lease.parent is None:    # a run's commands stay with the engine that sent the run
                self.engine_env.refresh(self.sessions.anybody)
            try:
                session = self.sessions.enter(lease)
                work(lease, session.uid)
            finally:
                self.sessions.leave(lease)
        finally:
            self.machine.release(lease)

    def screen(self, lease: Lease, uid: int) -> str:
        """The token of the user's screen, opened if need be and held for the lease."""
        try:
            found = self.screens.use(str(lease.user), uid, lease)
        except GuestLostError as exc:
            self.machine.lost(lease.epoch, str(exc))
            raise RefusalError("lost", f"the machine was lost: {exc}") from None
        return found.door.token

    def probe(self, epoch: int) -> None:
        """A command broke off: one accident of its own, unless the supervisor is gone as well."""
        try:
            self.sessions.guest.ask("hello")
        except GuestLostError as exc:
            self.machine.lost(epoch, str(exc))

    # -- the operator's requests --------------------------------------------------------------

    def state(self) -> dict:
        """The operator's whole view. Reads only, and answers in every state."""
        settings_error = ""
        try:
            self.machine.settings()
        except RefusalError as exc:
            settings_error = exc.message
        return {**self.machine.describe(), "users": self.sessions.describe(),
                "settings_error": settings_error, "network": {**self.network.describe(),
                            "blocked": self.sessions.blocked.describe(),
                            "blocked_error": self.sessions.blocked.error}}

    def operate(self, op: str, message: dict) -> dict:
        """One request that needs no lease."""
        if op == "state":
            return self.state()
        if op == "power_off":
            self.machine.power_off()
            return {"ok": True}
        user = User.parse(message["user"])
        if op == "forget_user":
            return {"ok": True, "forgotten": self.sessions.forget_user(user)}
        epoch = self.machine.epoch
        try:
            return {"ok": True, "ended": self.screens.end(str(user))}
        except GuestLostError as exc:
            self.machine.lost(epoch, str(exc))
            raise RefusalError("lost", f"the machine was lost: {exc}") from None


class Server(socketserver.ThreadingUnixStreamServer):
    """The socket callers connect to."""

    daemon_threads = True
    request_queue_size = 64

    def __init__(self, path: Path, key: str, broker: Broker) -> None:
        self.key = key
        self.broker = broker
        self._strangers: list[Wire] = []
        self._counting = threading.Lock()
        path.unlink(missing_ok=True)
        super().__init__(str(path), _Connection)
        path.chmod(0o600)

    @contextlib.contextmanager
    def stranger(self, wire: Wire) -> Iterator[None]:
        """Entered until the caller has shown the key, or has not."""
        with self._counting:
            self._strangers.append(wire)
            crowded = self._strangers.pop(0) if len(self._strangers) > STRANGERS_MAX else None
        if crowded is not None:
            crowded.close()
        try:
            yield
        finally:
            with self._counting:
                if wire in self._strangers:
                    self._strangers.remove(wire)


class _Connection(socketserver.BaseRequestHandler):
    server: Server

    def handle(self) -> None:
        wire = Wire(self.request)
        try:
            self._admit(wire)
            message = wire.recv()
            if message is not None:
                self._answer(wire, message)
        except RefusalError as exc:
            _tell(wire, exc.reply())
        except OSError as exc:
            log.info("a caller is gone: %s", exc)
        except Exception as exc:
            log.exception("a request failed")
            _tell(wire, RefusalError("refused", "the broker failed: "
                                     f"{type(exc).__name__}: {exc}", "unknown").reply())
        finally:
            wire.close()

    def _admit(self, wire: Wire) -> None:
        """Read the first line, which is short, and nothing after it unless it is the key."""
        given = b""
        with self.server.stranger(wire), contextlib.suppress(RefusalError):     # longer than a key
            given = wire.read_line().strip()
        if not hmac.compare_digest(given, self.server.key.encode()):
            raise RefusalError("unauthorised", "the key is missing or wrong")

    def _answer(self, wire: Wire, message: dict) -> None:
        if (spoken := message.pop("protocol", None)) != PROTOCOL:
            raise RefusalError("bad_request", f"the broker speaks protocol {PROTOCOL}, not "
                                              f"{spoken}")
        op = message.get("op")
        if not isinstance(op, str) or op not in _SHAPES:
            raise RefusalError("bad_request", f"no such request: {op!r}")
        fields(message, {"op": str, **_SHAPES[op]})
        if op in ("run", "viewer"):
            self._session(wire, op, message)
        elif op == "call":
            self._call(wire, message)
        else:
            wire.send(self.server.broker.operate(op, message))

    def _session(self, wire: Wire, op: str, message: dict) -> None:
        """A run's or a viewer's lease: granted, then held until it is over."""
        broker = self.server.broker
        lease = Lease(op, User.parse(message["user"]), broker.clock(),
                      run_id=message.get("run_id", ""), tree=parse(message.get("tree", [])))
        _watch(wire, lease)

        def work(lease: Lease, uid: int) -> None:
            reply: dict = {"ok": True, "lease": lease.id, "uid": uid}
            if op == "viewer":
                reply["token"] = broker.screen(lease, uid)
            else:
                reply["screen_error"] = ""
                if message["screen"]:
                    try:
                        broker.screen(lease, uid)
                    except RefusalError as exc:
                        if exc.code == "lost":
                            raise
                        reply["screen_error"] = exc.message
            waiting.over()
            wire.send(reply)
            lease.over.wait()
            if lease.why != HUNG_UP:
                _tell(wire, {"event": "ended", "why": lease.why, "message": lease.message})

        with _Waiting(wire) as waiting:
            broker.hold(lease, waiting, work)

    def _call(self, wire: Wire, message: dict) -> None:
        """One command under a lease of its own."""
        broker = self.server.broker
        user = User.parse(message["user"])
        _check_command(message)
        parent = None
        if message["lease"] is not None:
            parent = broker.machine.leases.get(message["lease"])
            if (parent is None or parent.kind != "run" or parent.user != user
                    or parent.over.is_set()):
                raise RefusalError("refused", "the run this command belongs to holds no lease on "
                                              "the machine any more")
        lease = Lease("call", user, broker.clock(), parent=parent, tree=parse(message["tree"]))
        call = Call(broker.sessions.guest, wire, lease, broker.sessions.blocked)
        _watch(wire, lease, call.term)

        def work(lease: Lease, uid: int) -> None:
            if message["screen"]:
                broker.screen(lease, uid)
            lease.refuse_if_over()
            waiting.over()
            call.run(uid, {name: message[name] for name in ("argv", "cwd", "env", "spec")})

        try:
            with _Waiting(wire) as waiting:
                broker.hold(lease, waiting, work)
        except RefusalError as exc:
            if exc.code == "lost" and not lease.over.is_set():
                broker.probe(lease.epoch)
            raise


def _check_command(message: dict) -> None:
    texts = [*message["argv"], *message["env"].values()]
    if not message["argv"] or not all(isinstance(text, str) and "\0" not in text
                                      for text in texts):
        raise RefusalError("bad_request", "argv is not a list of words, or env not one of texts")
    if not message["cwd"].startswith("/"):
        raise RefusalError("bad_request", f"cwd {message['cwd']!r} is not an absolute path")


def _watch(wire: Wire, lease: Lease, term: Callable[[], None] | None = None) -> None:
    """End the lease when its connection ends, and pass on the one thing a caller may still say."""
    lease.cut = wire.close

    def read() -> None:
        with contextlib.suppress(OSError, ValueError, RefusalError):
            while (message := wire.recv()) is not None:
                if term is None or message != {"signal": "TERM"}:
                    break
                term()
        lease.end(HUNG_UP)

    threading.Thread(target=read, daemon=True).start()


def _tell(wire: Wire, message: dict) -> None:
    """Send a last word to a caller that may be gone."""
    with contextlib.suppress(OSError):
        wire.send(message)
