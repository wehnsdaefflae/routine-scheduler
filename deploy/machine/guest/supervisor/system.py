"""Everything of the supervisor that needs root or the guest's kernel, behind one class.

`users`, `commands` and `screens` decide what is done and in which order; `System` does it. A test
puts another object with the same methods in its place and runs the rest as a plain process.
"""
from __future__ import annotations

import importlib.util
import json
import os
import pwd
import select
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import IO, Any

from . import cgroups, links, mounts
from .wire import Message, RefusedError

#: Where the image puts the scheduler's own Landlock wrapper (deploy/Dockerfile.machine).
LANDLOCK = Path("/usr/local/lib/rsched-machine/landlock.py")
#: What a screen finds as its resolver (`machine.guest.boot` writes it).
SCREENS_RESOLVER = Path("/etc/rsched-machine/screens-resolv.conf")
#: The host's side of what a user finds in its own /run.
USERS_DIR = Path("/run/rsched-machine/users")
#: What one user may put there. The guest's own /run, which every log-in and the system write to,
#: must not be a user's to fill.
_OWN_ROOM = "mode=755,size=16m,nr_inodes=4k"
DOOR = Path("/run/rsched-machine/screen-door.sock")
#: Below what the broker waits for the request each is part of: past that it gives the whole machine
#: up, with everybody in it, and a refusal concerns one user.
_LOGIN_TIMEOUT_S = 40.0
_JOB_TIMEOUT_S = 15.0
_ACCOUNT_TIMEOUT_S = 5.0
_STATUS_LINE_MAX = 64 * 1024


def _own(module: str) -> list[str]:
    """The command that runs one of this package's modules as a process."""
    return [sys.executable, "-s", "-P", "-m", f"{__package__}.{module}"]


def _own_env() -> dict[str, str]:
    return {"PATH": os.defpath, "PYTHONPATH": str(Path(__file__).parents[3]), "LANG": "C.UTF-8"}


class Space:
    """A mount namespace the supervisor keeps alive by an open descriptor (`namespace`)."""

    def __init__(self, fd: int) -> None:
        self.fd = fd

    @classmethod
    def open(cls, job: str, seconds: float, **details: object) -> Space:
        """Make a namespace with the job `job` of `namespace` and take hold of it. One that takes
        too long is ended: emptying a user's temporary folder goes on where it stopped next time.
        """
        proc = subprocess.Popen(_own("namespace"), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                env=_own_env(), text=True)
        assert proc.stdin is not None  # noqa: S101 — made with both pipes above
        assert proc.stdout is not None  # noqa: S101 — likewise
        try:
            proc.stdin.write(json.dumps({"do": job, "space": None, **details}) + "\n")
            proc.stdin.flush()
            if not select.select([proc.stdout], [], [], seconds)[0]:
                proc.kill()
                raise RefusedError("the user's home was not ready within "
                                   f"{seconds:g} s; it may be the next time")
            _answer(proc.stdout.readline())
            return cls(os.open(f"/proc/{proc.pid}/ns/mnt", os.O_RDONLY | os.O_CLOEXEC))
        finally:
            _reap_aside(proc)       # the end of its input ends it

    def do(self, job: str, *, into: Space | None = None, **details: object) -> Message:
        """Run one job of `namespace` inside; its failure is a refusal. One that takes something
        from here to another namespace is given that one as `into`.
        """
        fds = {"space": self.fd} | ({} if into is None else {"into": into.fd})
        proc = subprocess.Popen(_own("namespace"), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                env=_own_env(), text=True, pass_fds=tuple(fds.values()))
        try:
            said, _ = proc.communicate(json.dumps({"do": job, **fds, **details}) + "\n",
                                       timeout=_JOB_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            proc.kill()
            _reap_aside(proc)
            raise RefusedError(f"changing the user's file system ({job}) took longer than "
                               f"{_JOB_TIMEOUT_S:g} s") from None
        return _answer(said)

    def release(self) -> None:
        """Let go of the namespace; it ends with the last process in it."""
        os.close(self.fd)


def _reap_aside(proc: subprocess.Popen[str]) -> None:
    """Close its input and wait for its end without holding anybody up: a long system call does not
    end by a signal.
    """
    threading.Thread(target=proc.communicate, daemon=True).start()


def _answer(line: str) -> Message:
    if not line:
        raise RefusedError("the guest could not change the user's file system (see its journal)")
    reply: Message = json.loads(line)
    if "error" in reply:
        raise RefusedError(str(reply["error"]))
    return reply


@dataclass
class Program:
    """A program started as a user, and what `launch` reports of it."""

    process: subprocess.Popen[bytes]
    status: IO[bytes]

    def next_status(self, seconds: float | None = None) -> Message | None:
        """The next thing that happened to it; None when its whole group was killed. With `seconds`,
        which is for the first one, a refusal when nothing is said by then.
        """
        if seconds is not None and not select.select([self.status], [], [], max(0, seconds))[0]:
            raise RefusedError("the program did not begin in time")
        line = self.status.readline(_STATUS_LINE_MAX)
        return json.loads(line) if line.endswith(b"\n") else None

    def finish(self) -> None:
        """Reap it and let go of its descriptors. Its group must be empty."""
        self.process.wait()
        for stream in (self.status, self.process.stdout, self.process.stderr):
            if stream is not None:
                stream.close()


class System:
    """The guest's kernel and system files, as root."""

    def __init__(self) -> None:
        self._root = cgroups.delegated()
        self._limits = cgroups.Limits.here()
        self._landlock = _module(LANDLOCK)
        self._accounts = threading.Lock()
        self._memory = threading.Lock()

    def why_not_ready(self) -> str:
        """Why no user can be logged in, or "". Landlock without its rule for TCP would leave
        `net: none` without effect, so an older kernel counts as unfit.
        """
        abi, needed = self._landlock.abi_version(), self._landlock.NET_ABI
        if abi < needed:
            return f"the guest's kernel has Landlock ABI {abi}, and {needed} is needed"
        if not links.up():
            return "the guest's network links are not up"
        return ""

    def set_clock(self, seconds: float) -> None:
        time.clock_settime(time.CLOCK_REALTIME, seconds)

    def add_account(self, uid: int, user: str, home: str) -> None:
        """The account `u<uid>` with a group of the same number."""
        name = f"u{uid}"
        with self._accounts:
            try:
                pwd.getpwnam(name)
            except KeyError:
                _run("groupadd", "--gid", str(uid), name)
                _run("useradd", "--uid", str(uid), "--gid", str(uid), "--home-dir", home,
                     "--no-create-home", "--shell", "/bin/bash", "--comment",
                     user.replace(":", " ").replace(",", " "), name)
            own = USERS_DIR / str(uid)
            own.mkdir(parents=True, exist_ok=True)
            if not own.is_mount():
                mounts.mount("tmpfs", str(own), "tmpfs", mounts.NOSUID | mounts.NODEV, _OWN_ROOM)
            for sub in ("runtime", "vnc"):
                folder = own / sub
                folder.mkdir(exist_ok=True)
                os.chown(folder, uid, uid)
                folder.chmod(0o700)

    def add_networks(self, uid: int, addresses: Message) -> None:
        """The user's own networks, one for its commands and one for its screen."""
        with self._accounts:
            links.add(uid, addresses, _run)

    def remove_account(self, uid: int) -> None:
        """Remove the account with its networks and its control group, whose memory goes to the
        other users.
        """
        with self._memory:
            cgroups.Group(self._root.path / f"u{uid}").remove()
            cgroups.share_memory(self._root, self._limits)
        with self._accounts:
            links.remove(uid, _run)
            own = USERS_DIR / str(uid)
            shutil.rmtree(own, ignore_errors=True)      # all but the mount point
            if own.is_mount():
                mounts.unmount(str(own))
                own.rmdir()
            _run("userdel", f"u{uid}")

    def group(self, uid: int) -> cgroups.Group:
        with self._memory:
            return cgroups.for_user(self._root, uid, self._limits)

    def commands_space(self, uid: int, home: str, disk: str) -> Space:
        return Space.open("open_commands", _LOGIN_TIMEOUT_S, uid=uid, home=home, disk=disk,
                          runtime=str(USERS_DIR / str(uid) / "runtime"), door=str(DOOR))

    def screen_space(self, uid: int, home: str, disk: str) -> Space:
        own = USERS_DIR / str(uid)
        return Space.open("open_screen", _JOB_TIMEOUT_S, uid=uid, home=home, disk=disk,
                          runtime=str(own / "runtime"), vnc=str(own / "vnc"),
                          resolver=str(SCREENS_RESOLVER))

    def screen_sockets(self, uid: int) -> tuple[Path, Path]:
        """Where the user's VNC server and its agent listen, seen from here."""
        own = USERS_DIR / str(uid)
        return own / "vnc" / "vnc.sock", own / "runtime" / "desktop-agent.sock"

    def jailed(self, spec: Message, argv: list[str]) -> list[str]:
        """`argv` behind the Landlock wrapper, which refuses to run it when the jail does not
        close.
        """
        return [sys.executable, "-I", str(LANDLOCK), *self._landlock.encode(spec), "--", *argv]

    def start(self, group: cgroups.Group, space: Space, job: Mapping[str, Any], *,
              on_screen: bool = False) -> Program:
        """Start `job` (`uid`, `argv`, `cwd`, `env`) through `launch`, in the user's own network and
        in `group` from its first moment. Only a command's output is kept; a screen's session writes
        its own log.
        """
        with self._memory:          # a user that held more than its part may have let go of it
            cgroups.share_memory(self._root, self._limits)
        output = subprocess.DEVNULL if on_screen else subprocess.PIPE
        reading, writing = os.pipe()
        network = os.open(links.namespace(job["uid"], "screens" if on_screen else "commands"),
                          os.O_RDONLY | os.O_CLOEXEC)
        try:
            process = subprocess.Popen(
                [*_own("launch"), str(writing)], stdin=subprocess.PIPE, stdout=output,
                stderr=output, env=_own_env(), pass_fds=(writing, space.fd, network),
                start_new_session=True)
        except OSError:
            os.close(reading)
            raise
        finally:
            os.close(writing)
            os.close(network)
        hand_over(process, group, {**job, "space": space.fd, "net": network})
        return Program(process, os.fdopen(reading, "rb"))


def hand_over(process: subprocess.Popen[bytes], group: cgroups.Group, job: Message) -> None:
    """Put a waiting `launch` into its group, then give it its job: it does nothing before, so
    whatever it starts is in the group too.
    """
    assert process.stdin is not None  # noqa: S101 — always started with a pipe
    try:
        with process.stdin as line:
            group.add(process.pid)
            line.write(json.dumps(job).encode() + b"\n")
    except (BrokenPipeError, ProcessLookupError):
        pass                        # it was killed already; its status stream ends without a word


def _run(*argv: str) -> None:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, check=False,
                              timeout=_ACCOUNT_TIMEOUT_S,
                              env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"})
    except subprocess.TimeoutExpired:
        raise RefusedError(f"{argv[0]} took longer than {_ACCOUNT_TIMEOUT_S:g} s") from None
    if done.returncode != 0:
        raise RefusedError(f"{argv[0]} failed: {done.stderr.strip()[:300]}")


def _module(path: Path) -> ModuleType:
    """A module loaded from a file outside this package."""
    spec = importlib.util.spec_from_file_location(path.stem, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"{path} is not a Python module")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
