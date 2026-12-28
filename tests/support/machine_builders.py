"""The machine's broker (deploy/machine/broker) over real Unix sockets, with what needs a server
replaced: the hypervisor, the guest's supervisor, the root helper and the file daemon. All of them
write one common log, so a test can read the order in which things happened to the machine."""

from __future__ import annotations

import base64
import contextlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "deploy"))

from machine.broker.blocked import Blocked
from machine.broker.config import Environment, read_settings
from machine.broker.engineenv import EngineEnv
from machine.broker.guest import Guest
from machine.broker.hypervisor import HypervisorError
from machine.broker.lifecycle import Machine
from machine.broker.network import Network
from machine.broker.screens import Screens
from machine.broker.server import Broker, Server, ensure_key
from machine.broker.sessions import Sessions
from machine.broker.snapshot import Snapshot
from machine.broker.users import Users
from machine.broker.wire import RefusalError, Wire

ALPHA = {"home": "routines", "slug": "alpha"}
BETA = {"home": "routines", "slug": "beta"}
#: How long a test waits for something another thread does.
WAIT_S = 10


def until(true: Callable[[], object], what: str = "it") -> None:
    """Return once `true()` holds; fail the test when it does not in time."""
    deadline = time.monotonic() + WAIT_S
    while not true():
        assert time.monotonic() < deadline, f"{what} did not happen in {WAIT_S} s"
        time.sleep(0.005)


class Clock:
    """A clock the test moves; sleeping moves it too."""

    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class FakeSupervisor:
    """The guest's supervisor: the vsock handshake, the protocol, and commands run right here."""

    def __init__(self, path: Path, log: list[str]) -> None:
        self.path = path
        self.log = log
        self.refuse: dict[str, str] = {}
        #: Requests at which the guest dies, connection and all.
        self.vanish: set[str] = set()
        #: Held by a test that wants the guest to take its time over a request, by operation.
        self.gates: dict[str, threading.Event] = {}
        #: What the guest says in place of a command's exit.
        self.gives_up = ""
        self.asked: list[dict] = []
        self.clock: float | None = None
        #: The users whose screen's session is there.
        self.screens: set[int] = set()
        self.open: set[socket.socket] = set()
        self.children: set[subprocess.Popen] = set()
        self.listener: socket.socket | None = None

    def start(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.unlink(missing_ok=True)
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.listener.bind(str(self.path))
        self.listener.listen()
        threading.Thread(target=self._accept, args=(self.listener,), daemon=True).start()

    def stop(self) -> None:
        """The guest is gone: every connection breaks and every command with it."""
        if self.listener is not None:
            with contextlib.suppress(OSError):
                self.listener.shutdown(socket.SHUT_RDWR)
            self.listener.close()
            self.listener = None
        for sock in list(self.open):
            with contextlib.suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)
        for child in list(self.children):
            _kill(child, signal.SIGKILL)
        self.screens.clear()

    def _accept(self, listener: socket.socket) -> None:
        while True:
            try:
                sock, _ = listener.accept()
            except OSError:
                return
            self.open.add(sock)
            threading.Thread(target=self._serve, args=(sock,), daemon=True).start()

    def _serve(self, sock: socket.socket) -> None:
        wire = Wire(sock)
        try:
            assert wire.read_line() == b"CONNECT 7000\n"
            sock.sendall(b"OK 1234\n")
            request = wire.recv()
            if request is not None:
                self._answer(wire, request)
        except OSError:
            pass
        finally:
            self.open.discard(sock)
            wire.close()

    def _answer(self, wire: Wire, request: dict) -> None:
        op = request["op"]
        self.asked.append(request)
        if op != "hello" and not (op == "start_screen" and request["uid"] in self.screens):
            self.log.append(f"guest {op}" + (f" {request['uid']}" if "uid" in request else ""))
        if op in self.gates:
            assert self.gates[op].wait(WAIT_S), f"nobody let {op} go on"
        if op in self.vanish:
            self.stop()
            return
        if op in self.refuse:
            wire.send({"error": {"code": "refused", "message": self.refuse[op]}})
        elif op == "run":
            self._run(wire, request)
        elif op == "connect_screen":
            wire.send({"ok": True})
            while data := wire.read_some():
                wire.sock.sendall(data.upper())
        else:
            if op == "set_clock":
                self.clock = request["time"]
            more: dict = {"protocol": 1} if op == "hello" else {}
            if op == "start_screen":
                more = {"started": request["uid"] not in self.screens}
                self.screens.add(request["uid"])
            elif op in ("stop_screen", "end_user"):
                self.screens.discard(request["uid"])
            wire.send({"ok": True, **more})

    def _run(self, wire: Wire, request: dict) -> None:
        child = subprocess.Popen(request["argv"], cwd=request["cwd"], env=request["env"],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 start_new_session=True)
        self.children.add(child)
        wire.send({"started": True})

        def listen() -> None:
            with contextlib.suppress(OSError, RefusalError):
                while (message := wire.recv()) is not None:
                    self.log.append(f"signal {message['signal']}")
                    _kill(child, getattr(signal, f"SIG{message['signal']}"))
            _kill(child, signal.SIGKILL)

        def carry(name: str) -> None:
            stream = getattr(child, name)
            with contextlib.suppress(OSError):
                while data := stream.read1(65536):
                    wire.send({name: base64.b64encode(data).decode()})
            stream.close()

        threads = [threading.Thread(target=carry, args=(n,)) for n in ("stdout", "stderr")]
        threading.Thread(target=listen, daemon=True).start()
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        code = child.wait()
        self.children.discard(child)
        if self.gives_up:
            wire.send({"error": {"code": "refused", "message": self.gives_up}})
            return
        wire.send({"exit": {"code": code if code >= 0 else None,
                            "signal": -code if code < 0 else None}})


def _kill(child: subprocess.Popen, signum: int) -> None:
    if child.poll() is None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(child.pid, signum)


class FakeHypervisor:
    """The hypervisor's side of the machine: it starts and ends the guest, and nothing else."""

    def __init__(self, supervisor: FakeSupervisor, snapshot: Path, log: list[str]) -> None:
        self.supervisor = supervisor
        self.snapshot = snapshot
        self.log = log
        self.up = False
        #: Steps that fail, with what the hypervisor says.
        self.fail: dict[str, str] = {}
        #: Held by a test that wants a step to take its time.
        self.gates: dict[str, threading.Event] = {}
        self.devices: set[str] = set()

    def _step(self, name: str) -> None:
        self.log.append(name)
        if name in self.gates:
            assert self.gates[name].wait(WAIT_S), f"nobody let {name} go on"
        if name in self.fail:
            raise HypervisorError(self.fail[name])

    def alive(self) -> bool:
        return self.up

    def boot(self, memory_mb: int) -> None:
        self._step("boot")
        self.up = True
        self.supervisor.start()

    def restore(self, snapshot: Path) -> None:
        assert not (snapshot / "READY.json").exists(), "a snapshot is claimed before it is used"
        assert (snapshot / "memory").read_text() == "saved"
        self._step("restore")
        self.up = True
        self.supervisor.start()

    def save(self, snapshot: Path) -> None:
        assert not self.devices, "a folder or home that is attached is dead after a resume"
        self._step("save")
        (snapshot / "memory").write_text("saved")
        self.kill()

    def power_off(self) -> None:
        if self.up:
            self._step("power off")
        self.kill()

    def kill(self) -> None:
        self.up = False
        self.devices.clear()
        self.supervisor.stop()

    def log_tail(self) -> str:
        return "[serial.log] the last words"

    def attach_disk(self, name: str, image: Path) -> None:
        assert image.exists()
        self._step(f"attach {name}")
        self.devices.add(name)

    def attach_folder(self, tag: str, sock: Path) -> None:
        self._step(f"attach {tag}")
        self.devices.add(tag)

    def detach(self, name: str) -> None:
        self._step(f"detach {name}")
        self.devices.discard(name)


class FakeHelper:
    """The root helper without root: a staged entry is a hard link or a link, never a mount."""

    def __init__(self, root: Path, log: list[str]) -> None:
        self.root = root
        self.log = log
        self.staged: dict[int, dict[str, str]] = {}
        self.rules: list[tuple[str, list[str]]] = []
        self.names: list[str] = []
        #: What the network rule refused and nobody has read yet.
        self.unread: list[dict] = []
        self.refuse: dict[str, str] = {}

    def stage_dir(self, uid: int) -> Path:
        return self.root / str(uid)

    def _say(self, op: str, uid: int) -> None:
        self.log.append(f"{op} {uid}")
        if op in self.refuse:
            raise RefusalError("refused", self.refuse[op])

    def bind(self, uid: int, entries) -> list[str]:
        self._say("bind", uid)
        skipped = []
        stage = self.staged.setdefault(uid, {})
        for entry in entries:
            if not Path(entry.path).exists():
                if not entry.optional:
                    raise RefusalError("refused", f"{entry.path} cannot be shared")
                skipped.append(entry.path)
                continue
            stage[entry.path] = entry.mode
            place = self.stage_dir(uid) / entry.path[1:]
            place.parent.mkdir(parents=True, exist_ok=True)
            if Path(entry.path).is_file():
                os.link(entry.path, place)
        return skipped

    def unbind(self, uid: int, paths) -> None:
        self._say("unbind", uid)
        for path in paths:
            del self.staged[uid][path]
            place = self.stage_dir(uid) / path[1:]
            if place.is_file():
                place.unlink()

    def unstage(self, uid: int) -> None:
        self._say("unstage", uid)
        self.staged.pop(uid, None)
        shutil.rmtree(self.stage_dir(uid), ignore_errors=True)

    def firewall(self, mode: str, addresses, names) -> None:
        if "firewall" in self.refuse:
            raise RefusalError("refused", self.refuse["firewall"])
        self.rules.append((mode, list(addresses)))
        self.names = list(names)

    def blocked(self) -> list[dict]:
        if "blocked" in self.refuse:
            raise RefusalError("refused", self.refuse["blocked"])
        unread, self.unread = self.unread, []
        return unread


class FakeDaemon:
    """A file daemon that serves nothing and writes down when it starts and ends."""

    def __init__(self, log: list[str], uid: int) -> None:
        self.log = log
        self.uid = uid
        log.append(f"serve {uid}")

    def stop(self) -> None:
        self.log.append(f"unserve {self.uid}")


class Caller:
    """One connection to the broker, as a client of the protocol sees it."""

    def __init__(self, path: Path, key: str, message: dict) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(WAIT_S)
        sock.connect(str(path))
        self.wire = Wire(sock)
        sock.sendall(f"{key}\n{json.dumps(message)}\n".encode())     # at once: a wrong key ends it

    def next(self) -> dict | None:
        """The next message that is not about waiting."""
        while (message := self.wire.recv()) is not None and "waiting" in message:
            pass
        return message

    def rest(self) -> list[dict]:
        """Everything until the broker closes."""
        out = []
        while (message := self.next()) is not None:
            out.append(message)
        return out

    def close(self) -> None:
        self.wire.close()


class World:
    """A broker with everything around it, in a directory of its own."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.home = root / "home"
        self.log: list[str] = []
        self.clock = Clock()
        self.free_mb = 100_000
        #: What this "container" may use in all; None is what every context except the real
        #: machine container knows, and the test world is one of those.
        self.ceiling_mb: int | None = None
        self.callers: list[Caller] = []
        for slug in ("alpha", "beta", "gamma", "delta"):
            self.routine(slug).mkdir(parents=True)
        checkout, image = root / "checkout", root / "image"
        for folder in (checkout, image, root / "venv"):
            folder.mkdir()
        (checkout / "uv.lock").write_text("lock 1")
        (checkout / "pyproject.toml").write_text("project")
        (image / "image-id").write_text("image 1\n")
        self.env = Environment(home=self.home, control=root / "c", state=root / "s",
                               share_roots=(self.home,), checkout=checkout, image=image,
                               engine_env=root / "venv", runtime=root / "r")
        self.env.state.mkdir()
        self.key = ensure_key(self.env.control / "key")
        self.settings()
        self.synced: list[str] = []
        self.names: dict[str, set[str]] = {}
        self.supervisor = FakeSupervisor(self.env.state / "run" / "vsock.sock", self.log)
        self.server: Server | None = None
        self.start()

    def start(self) -> None:
        """Start the broker, also a second one over the first one's files."""
        env = self.env

        def settings():
            return read_settings(env.control / "settings.json")

        self.hypervisor = FakeHypervisor(self.supervisor, env.state / "snapshot", self.log)
        self.helper = FakeHelper(env.runtime, self.log)
        guest = Guest(self.supervisor.path)
        self.machine = Machine(self.hypervisor, guest, Snapshot(env), settings, clock=self.clock,
                               sleep=self.clock.sleep, free_mb=lambda: self.free_mb,
                               ceiling_mb=lambda: self.ceiling_mb)
        self.users = Users(env, self.clock)
        self.screens = Screens(env.state / "run" / "screens", guest,
                               lambda: settings().max_screens, self.clock)
        self.sessions = Sessions(env, self.machine, self.hypervisor, guest, self.helper,
                                 self.users, self.screens,
                                 Blocked(self.helper.blocked, self.clock),
                                 lambda _stage, _sock, _log, uid: FakeDaemon(self.log, uid))
        self.network = Network(settings, self.helper, self.clock,
                               lambda name: self.names.get(name, set()))
        engine_env = EngineEnv(env.checkout, env.engine_env,
                               lambda *_: self.synced.append("sync"))
        self.broker = Broker(self.machine, self.sessions, self.screens, self.network, engine_env,
                             self.clock)
        self.server = Server(env.control / "b.sock", self.key, self.broker)
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()

    def routine(self, slug: str) -> Path:
        return self.home / "routines" / slug

    def settings(self, **changes: object) -> None:
        """Write the operator's settings, the defaults with `changes`."""
        row = {"version": 1, "memory_mb": 4096, "idle_suspend_min": 5, "max_screens": 3,
               "fresh_boot_h": 24, "network": {"mode": "allow", "entries": []}, **changes}
        (self.env.control / "settings.json").write_text(json.dumps(row))

    def ask(self, op: str, **request: object) -> Caller:
        """Send one request and return the open connection."""
        assert self.server is not None
        caller = Caller(self.env.control / "b.sock", self.key,
                        {"op": op, "protocol": 1, **request})
        self.callers.append(caller)
        return caller

    def run(self, user: dict = ALPHA, *, screen: bool = False, tree: list | None = None,
            run_id: str = "r1") -> Caller:
        return self.ask("run", user=user, run_id=run_id, screen=screen, tree=tree or [])

    def viewer(self, user: dict = ALPHA) -> Caller:
        return self.ask("viewer", user=user)

    def call(self, script: str, user: dict = ALPHA, *, lease: str | None = None,
             screen: bool = False, tree: list | None = None) -> Caller:
        """Run `script` in a shell in the machine."""
        return self.ask("call", user=user, lease=lease, argv=["sh", "-c", script], cwd="/",
                        env={"PATH": os.environ["PATH"]}, spec={"net": True}, screen=screen,
                        tree=tree or [])

    def state(self) -> dict:
        found = self.ask("state").next()
        assert found is not None
        return found

    def suspend(self) -> None:
        """Let the idle time pass with nobody there."""
        until(lambda: not self.machine.leases, "the last lease's end")
        self.clock.now += 5 * 60
        self.machine.tick()

    def close(self) -> None:
        for caller in self.callers:
            caller.close()
        if self.server is not None:
            until(lambda: not self.machine.leases, "every lease's end")
            self.server.shutdown()
            self.server.server_close()
        self.hypervisor.kill()


@contextlib.contextmanager
def machine_world(monkeypatch) -> Iterator[World]:
    """A `World` under a short path: a Unix socket's name holds 107 bytes, fewer than pytest's own
    directories may need. A home disk is a file with a name, not 16 GB of filesystem."""
    monkeypatch.setattr("machine.broker.users.subprocess.run", lambda *_a, **_k: None)
    root = Path(tempfile.mkdtemp(prefix="mb-"))
    world = World(root)
    try:
        yield world
    finally:
        world.close()
        shutil.rmtree(root, ignore_errors=True)


@contextlib.contextmanager
def console_world(monkeypatch) -> Iterator[World]:
    """A `World` that the console in this process finds where it looks for the instance's own."""
    with machine_world(monkeypatch) as world:
        (world.env.control / "broker.sock").symlink_to("b.sock")
        monkeypatch.setenv("MACHINE_CONTROL", str(world.env.control))
        yield world


def output(frames: list[dict], stream: str = "stdout") -> str:
    """What a command wrote, from its frames."""
    return b"".join(base64.b64decode(f[stream]) for f in frames if stream in f).decode()
