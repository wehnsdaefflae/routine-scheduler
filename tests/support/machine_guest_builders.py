"""A guest supervisor as a plain process of this machine: its real doors over Unix sockets, its real
commands behind the real Landlock wrapper, and a stand-in for everything that needs root."""

from __future__ import annotations

import base64
import contextlib
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "deploy"))

from machine.guest.supervisor import server, system  # noqa: E402
from machine.guest.supervisor.users import Users  # noqa: E402
from machine.guest.supervisor.wire import RefusedError  # noqa: E402

UID = 20000
ADDRESSES = {"commands": "192.0.2.2", "screens": "192.0.2.130"}
#: `launch` without the namespaces and the keyring, which a container may not make: what is left
#: starts the program and reports of it.
_LAUNCH = """
import sys
sys.path.insert(0, {deploy!r})
from machine.guest.supervisor import launch
launch.enter = lambda job: None
launch.own_processes = lambda: None
launch.own_keyring = lambda: None
sys.exit(launch.main())
"""


def _parents() -> dict[int, int]:
    """Every living process and its parent."""
    found = {}
    for stat in Path("/proc").glob("[0-9]*/stat"):
        with contextlib.suppress(OSError):
            state, parent = stat.read_text().rpartition(")")[2].split()[:2]
            if state != "Z":
                found[int(stat.parent.name)] = int(parent)
    return found


class PlainGroup:
    """`cgroups.Group` by descent: what was added, and everything that descends from it."""

    def __init__(self, above: PlainGroup | None = None) -> None:
        self.above, self.seen, self.removed = above, set(), False
        self.children: list[PlainGroup] = []

    def child(self, _name: str) -> PlainGroup:
        self.children.append(PlainGroup(self))
        return self.children[-1]

    def add(self, pid: int) -> None:
        self.seen.add(pid)

    def pids(self) -> list[int]:
        parents = _parents()
        while more := {p for p, above in parents.items() if above in self.seen} - self.seen:
            self.seen |= more
        return [p for p in self.seen if p in parents] + [p for c in self.children for p in c.pids()]

    def _signal(self, signum: int) -> None:
        for pid in self.pids():
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signum)

    def terminate(self) -> None:
        self._signal(signal.SIGTERM)

    def kill(self) -> None:
        self._signal(signal.SIGKILL)

    def wait_empty(self, seconds: float) -> bool:
        return until(lambda: not self.pids(), seconds, fail=False)

    def remove(self) -> None:
        self.removed = True


class PlainSpace:
    """`system.Space` that writes its jobs down in its system's list."""

    def __init__(self, kind: str, plain: PlainSystem) -> None:
        self.kind, self.system = kind, plain
        self._ids = iter(range(100, 1000))

    def do(self, job: str, *, into: PlainSpace | None = None, **details: object) -> dict:
        self.system.jobs.append((self.kind, job, details | ({"into": into.kind} if into else {})))
        if job in self.system.fail:
            raise RefusedError(f"{job}: Device or resource busy")
        if job in ("mount_tree", "bind_tree"):
            return {"ok": True, "mounts": {p: next(self._ids) for p in details["paths"]}}
        return {"ok": True, "mount": next(self._ids)}

    def release(self) -> None:
        self.system.jobs.append((self.kind, "release", {}))


class PlainSystem:
    """`system.System` without root. `jobs` is everything it was asked for, in order; `fail` names
    the jobs that are refused."""

    def __init__(self, base: Path) -> None:
        self.base = base
        self.jobs: list[tuple] = []
        self.fail: set[str] = set()
        self.unready = ""
        self._landlock = system._module(REPO / "src/rsched/sandbox/landlock.py")

    def why_not_ready(self) -> str:
        return self.unready

    def set_clock(self, seconds: float) -> None:
        self.jobs.append(("system", "set_clock", seconds))

    def add_account(self, uid: int, user: str, home: str) -> None:
        self.jobs.append(("system", "add_account", (uid, user, home)))

    def add_networks(self, uid: int, addresses: dict[str, str]) -> None:
        self.jobs.append(("system", "add_networks", (uid, addresses)))
        if "add_networks" in self.fail:
            raise RefusedError("ip failed: File exists")

    def remove_account(self, uid: int) -> None:
        self.jobs.append(("system", "remove_account", uid))

    def group(self, _uid: int) -> PlainGroup:
        return PlainGroup()

    def _space(self, kind: str) -> PlainSpace:
        self.jobs.append((kind, "open", {}))
        if f"open {kind}" in self.fail:
            raise RefusedError("the disk did not appear")
        return PlainSpace(kind, self)

    def commands_space(self, _uid: int, _home: str, _disk: str) -> PlainSpace:
        return self._space("commands")

    def screen_space(self, _uid: int, _home: str, _disk: str) -> PlainSpace:
        return self._space("screen")

    def screen_sockets(self, uid: int) -> tuple[Path, Path]:
        return self.base / f"{uid}-vnc.sock", self.base / f"{uid}-agent.sock"

    def jailed(self, spec: dict, argv: list[str]) -> list[str]:
        return [sys.executable, "-I", self._landlock.__file__, *self._landlock.encode(spec), "--",
                *argv]

    def start(self, group: PlainGroup, _space: PlainSpace, job: dict, *,
              on_screen: bool = False) -> system.Program:
        output = subprocess.DEVNULL if on_screen else subprocess.PIPE
        reading, writing = os.pipe()
        process = subprocess.Popen(
            [sys.executable, "-c", _LAUNCH.format(deploy=str(REPO / "deploy")), str(writing)],
            stdin=subprocess.PIPE, stdout=output, stderr=output, pass_fds=(writing,))
        os.close(writing)
        system.hand_over(process, group, {**job, "space": None, "net": None})
        return system.Program(process, os.fdopen(reading, "rb"))

    def did(self, *kinds: str) -> list[str]:
        """The names of the jobs so far, of these kinds."""
        return [name for kind, name, _ in self.jobs if not kinds or kind in kinds]


class Guest:
    """The broker's side of a running supervisor."""

    def __init__(self, base: Path, plain: PlainSystem) -> None:
        self.path, self.door, self.system = base / "vsock", base / "door", plain
        self.users = Users(plain)  # type: ignore[arg-type]

    def open(self, message: object, path: Path | None = None) -> socket.socket:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(20)
        sock.connect(str(path or self.path))
        sock.sendall(message if isinstance(message, bytes) else json.dumps(message).encode() + b"\n")
        return sock

    def ask(self, op: str, **request: object) -> dict:
        with self.open({"op": op, **request}) as sock:
            return frames(sock)[0]

    def refusal(self, op: str, **request: object) -> str:
        """The words with which a request is refused."""
        error = self.ask(op, **request)["error"]
        assert error["code"] == "refused"
        return error["message"]

    def login(self, uid: int = UID, paths: tuple[str, ...] = ()) -> None:
        home = self.system.base / "home"
        home.mkdir(exist_ok=True)
        assert self.ask("login", uid=uid, user="routines/alpha", home=str(home),
                        disk=f"home-{uid}", **ADDRESSES) == {"ok": True}
        if paths:
            assert self.ask("mount_tree", uid=uid, tag=f"tree-{uid}", paths=list(paths)) == {"ok": True}

    def command(self, *argv: str, **changes: object) -> socket.socket:
        """The connection of a command that may read everything and write below the test's folder."""
        request = {"op": "run", "uid": UID, "argv": list(argv), "cwd": str(self.system.base),
                   "env": {"PATH": os.environ["PATH"]},
                   "spec": {"ro": ["/"], "rw": [str(self.system.base)], "net": False}, **changes}
        return self.open(request)


def frames(sock: socket.socket) -> list[dict]:
    """Every message until the other side closes."""
    with sock.makefile("rb") as stream:
        return [json.loads(line) for line in stream]


def output(found: list[dict], stream: str) -> bytes:
    return b"".join(base64.b64decode(f[stream]) for f in found if stream in f)


def until(holds, seconds: float = 15, *, fail: bool = True) -> bool:
    deadline = time.monotonic() + seconds
    while not holds():
        if time.monotonic() > deadline:
            assert not fail, "it did not come about"
            return False
        time.sleep(0.02)
    return True


@contextlib.contextmanager
def running_guest(base: Path) -> Iterator[Guest]:
    """A supervisor serving both its doors below `base`."""
    guest = Guest(base, PlainSystem(base))
    doors = [(server.listen_unix(guest.path, 0o600), server.answer_broker(guest.users)),
             (server.listen_unix(guest.door, 0o666), server.answer_screen(guest.users))]
    for listener, handle in doors:
        threading.Thread(target=server.serve, args=(listener, handle), daemon=True).start()
    try:
        yield guest
    finally:
        for listener, _ in doors:
            with contextlib.suppress(OSError):
                listener.shutdown(socket.SHUT_RDWR)
            listener.close()
        for user in list(guest.users._users.values()):
            if user is not None:
                user.group.kill()
