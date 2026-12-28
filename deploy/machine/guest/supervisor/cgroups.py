"""The control groups that hold a user's processes: its limits, and an end that nothing escapes.

One group per user carries the limits; below it every command and the screen have a group of
their own. systemd delegates the subtree to the supervisor's service and keeps the supervisor in a
sibling group (`DelegateSubgroup=`), so the users' groups lie beside it and not above it.

The memory limits of the users never add up to more than ALL_USERS_MEMORY: the kernel then runs out
of memory only inside one user's limit, and kills only there. No limit is `memory.high`: the guest
has no swap, so a program above it could give nothing back and would stand still.
"""
from __future__ import annotations

import math
import os
import signal
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .wire import RefusedError

#: How much of the guest's memory all users together may take. The rest is the supervisor's and the
#: system's, of whose processes none may be killed for what a user takes.
ALL_USERS_MEMORY = 7 / 8
#: The most that one user may take, alone or not, so that a second one finds room to log in.
ONE_USER_MEMORY = 3 / 4
#: The least with which a user is logged in.
LEAST_MEMORY = 1 / 16
#: How long log-ins and commands may wait for memory to be given back. It is asked for in steps,
#: because one request to the kernel cannot be cut short.
RECLAIM_S = 3.0
_RECLAIM_STEP = 16 * 2**20
#: Keeps the supervisor answering when a user takes all it can.
CPU_SHARE = 0.9
PROCESSES_MAX = 4096
CPU_PERIOD_US = 100_000
_CONTROLLERS = ("cpu", "memory", "pids")
_POLL_S = 0.02


@dataclass(frozen=True)
class Limits:
    """What the guest gives its users."""

    all_users_bytes: int
    one_user_bytes: int
    least_bytes: int
    processes: int
    cpu_quota_us: int

    @classmethod
    def of_guest(cls, memory_bytes: int, cpus: int) -> Limits:
        return cls(all_users_bytes=int(memory_bytes * ALL_USERS_MEMORY),
                   one_user_bytes=int(memory_bytes * ONE_USER_MEMORY),
                   least_bytes=int(memory_bytes * LEAST_MEMORY), processes=PROCESSES_MAX,
                   cpu_quota_us=int(cpus * CPU_PERIOD_US * CPU_SHARE))

    @classmethod
    def here(cls) -> Limits:
        """The limits for the guest this runs in."""
        return cls.of_guest(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES"),
                            os.cpu_count() or 1)

    def files(self) -> dict[str, str]:
        """What is the same for every user, whoever else is logged in."""
        return {"pids.max": str(self.processes),
                "cpu.max": f"{self.cpu_quota_us} {CPU_PERIOD_US}"}


class Group:
    """A control group and everything below it."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def child(self, name: str) -> Group:
        made = Group(self.path / name)
        made.path.mkdir(exist_ok=True)
        return made

    def write(self, name: str, value: object) -> None:
        (self.path / name).write_text(str(value), encoding="ascii")

    def memory(self, name: str) -> float:
        """One of the kernel's numbers of bytes; a limit that was never set is infinite."""
        text = (self.path / f"memory.{name}").read_text(encoding="ascii").strip()
        return math.inf if text == "max" else int(text)

    def add(self, pid: int) -> None:
        self.write("cgroup.procs", pid)

    def pids(self) -> list[int]:
        found: list[int] = []
        for listed in self.path.rglob("cgroup.procs"):
            try:
                found += map(int, listed.read_text(encoding="ascii").split())
            except OSError:
                continue            # a command's group that was removed meanwhile
        return found

    def terminate(self) -> None:
        """Ask every process to end."""
        for pid in self.pids():
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass

    def kill(self) -> None:
        """End every process, those being forked right now included."""
        try:
            (self.path / "cgroup.kill").write_text("1", encoding="ascii")
        except FileNotFoundError:
            pass

    def wait_empty(self, seconds: float) -> bool:
        """Whether no process was left within `seconds`."""
        deadline = time.monotonic() + seconds
        while self._populated():
            if time.monotonic() > deadline:
                return False
            time.sleep(_POLL_S)
        return True

    def _populated(self) -> bool:
        try:
            return "populated 1" in (self.path / "cgroup.events").read_text(encoding="ascii")
        except FileNotFoundError:
            return False

    def remove(self) -> None:
        """Remove the group and those below it, which must be empty."""
        try:
            for below in self.path.iterdir():
                if below.is_dir():
                    Group(below).remove()
            self.path.rmdir()
        except FileNotFoundError:
            pass


def delegated() -> Group:
    """The subtree systemd gave to this service."""
    own = Path("/proc/self/cgroup").read_text(encoding="ascii").strip().split("::", 1)[1]
    root = Group(Path("/sys/fs/cgroup" + own).parent)
    (root.path / "cgroup.subtree_control").write_text(
        " ".join(f"+{name}" for name in _CONTROLLERS), encoding="ascii")
    return root


def for_user(root: Group, uid: int, limits: Limits) -> Group:
    """A user's group, with its limits set before anything runs in it. Refused when the others hold
    so much memory that too little is left for it.
    """
    group = root.child(f"u{uid}")
    for name, value in limits.files().items():
        group.write(name, value)
    share_memory(root, limits)
    if group.memory("max") < limits.least_bytes:
        group.remove()
        raise RefusedError("the programs of the other users hold the machine's memory; this one "
                           "can log in when some of them have ended")
    return group


def parts(held: Mapping[str, int], limits: Limits) -> dict[str, int]:
    """Each user's memory limit: an equal part. One that holds more keeps it, or another's log-in
    would kill its programs, and the others share what is left.
    """
    left, room = dict(held), limits.all_users_bytes
    kept: dict[str, int] = {}
    while left:
        equal = min(room // len(left), limits.one_user_bytes)
        over = {name: size for name, size in left.items() if size > equal}
        if not over:
            return kept | dict.fromkeys(left, equal)
        kept |= over
        room -= sum(over.values())
        left = {name: size for name, size in left.items() if name not in over}
    return kept


def _give_back(group: Group, surplus: float, deadline: float) -> None:
    """Have the kernel drop what `group` holds of files it has read; no program loses anything."""
    while surplus > 0 and time.monotonic() < deadline:
        try:
            group.write("memory.reclaim", int(min(surplus, _RECLAIM_STEP)))
        except OSError:
            return                  # that was all it could
        surplus -= _RECLAIM_STEP


def share_memory(root: Group, limits: Limits) -> None:
    """Divide the memory among the users there are now. One thread at a time.

    What a user holds counts with a little of the free room above it, and never as more than its
    limit was: so the new limits cannot add up to more than the old ones did.
    """
    users = {listed.name: Group(listed) for listed in sorted(root.path.glob("u[0-9]*"))}
    if not users:
        return
    equal = limits.all_users_bytes // len(users)
    deadline = time.monotonic() + RECLAIM_S
    for group in users.values():
        _give_back(group, group.memory("current") - equal, deadline)
    was = {name: group.memory("max") for name, group in users.items()}
    held = {name: group.memory("current") for name, group in users.items()}
    above = max(0, limits.all_users_bytes - sum(held.values())) // (2 * len(users))
    new = parts({name: 0 if was[name] == math.inf else int(min(size + above, was[name]))
                 for name, size in held.items()}, limits)
    # What shrinks comes first, so that there is never too much on the way.
    for name in sorted(users, key=lambda name: new[name] - was[name]):
        if new[name] != was[name]:
            users[name].write("memory.max", new[name])
