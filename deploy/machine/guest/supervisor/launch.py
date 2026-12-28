"""Starts ONE program as a user: into its namespaces, down to its uid, and back with its status.

Runs as root in a process of its own (`python -m machine.guest.supervisor.launch FD`), which the
supervisor has put into the program's cgroup before it sends the job as one JSON line on standard
input. Two processes stay beside the program: this one, and the first process of the new process
namespace, which reaps orphans and with whose end the kernel ends everything the program left.

What happened goes to the inherited descriptor `FD` as JSON lines: `{"started": true}` once the
program runs, then `{"exit": {"code": …, "signal": …}}`; or `{"error": str}` when it never ran. A
stream that ends without either means that the whole group was killed.
"""
from __future__ import annotations

import ctypes
import json
import os
import platform
import signal
import sys
from pathlib import Path
from typing import Any

from . import mounts

_PR_SET_PDEATHSIG = 1
_PR_SET_NO_NEW_PRIVS = 38
#: No C library wraps this call, and its number is the architecture's.
KEYCTL = {"x86_64": 250, "aarch64": 219}[platform.machine()]
_JOIN_SESSION_KEYRING = 1

Job = dict[str, Any]


def _ignore(_signal: int, _frame: object) -> None:
    """A handler and not SIG_IGN, which the program would inherit."""


def _prctl(option: int, value: int) -> None:
    if ctypes.CDLL(None, use_errno=True).prctl(option, value, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "prctl failed")


def enter(job: Job) -> None:
    """Join the user's namespaces, and make those this program has to itself."""
    os.setns(job["space"], os.CLONE_NEWNS)
    if job["net"] is not None:
        os.setns(job["net"], os.CLONE_NEWNET)
        os.close(job["net"])
    os.close(job["space"])          # the program would inherit both
    os.unshare(os.CLONE_NEWNS | os.CLONE_NEWPID | os.CLONE_NEWIPC)
    # A folder that is given or taken while the program runs must still reach it.
    mounts.propagate(mounts.SLAVE)


def own_processes() -> None:
    """A /proc that shows this process namespace alone. Called from inside it."""
    mounts.mount("proc", "/proc", "proc", mounts.NOSUID | mounts.NODEV | mounts.NOEXEC)


def become(uid: int) -> None:
    """Drop from root to `uid` and its own group, for good."""
    if os.getuid() == 0:
        os.setgroups([])
        os.setresgid(uid, uid, uid)
        os.setresuid(uid, uid, uid)


def _give_up_protection() -> None:
    """The supervisor's unit shields it from the memory killer, and a program must not inherit
    that.
    """
    rank = Path("/proc/self/oom_score_adj")
    if int(rank.read_text(encoding="ascii")) < 0:
        rank.write_text("0", encoding="ascii")


def own_keyring() -> None:
    """A new session keyring. systemd gave the supervisor one, and every program that inherited it
    could read and write what any user's program keeps there, also after that user's log-off.
    """
    if ctypes.CDLL(None, use_errno=True).syscall(KEYCTL, _JOIN_SESSION_KEYRING, None) < 0:
        raise OSError(ctypes.get_errno(), "no session keyring of its own")


def _program(job: Job, failure: int) -> None:
    """The program's own process; returns never. Why it could not start goes to `failure`,
    which a successful exec closes.
    """
    try:
        os.setsid()
        _give_up_protection()
        become(job["uid"])
        own_keyring()
        os.umask(0o022)
        _prctl(_PR_SET_NO_NEW_PRIVS, 1)
        os.chdir(job["cwd"])
        os.execve(job["argv"][0], job["argv"], job["env"])  # noqa: S606 — the whole purpose
    except OSError as exc:
        where = f" ({os.fsdecode(exc.filename)})" if exc.filename else ""
        os.write(failure, f"{exc.strerror or exc}{where}".encode())
    finally:
        os._exit(127)


def _report(status: int, message: Job) -> None:
    os.write(status, json.dumps(message).encode() + b"\n")


def first_process(job: Job, status: int) -> None:
    """The process namespace's first process: starts the program and answers with how it ended."""
    _prctl(_PR_SET_PDEATHSIG, signal.SIGKILL)
    own_processes()
    reading, writing = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(reading)
        _program(job, writing)
    os.close(writing)
    why = b""
    while chunk := os.read(reading, 4096):
        why += chunk
    if why:
        _report(status, {"error": why.decode("utf-8", "replace")})
        return
    _report(status, {"started": True})
    while True:
        ended, how = os.wait()
        if ended == pid:
            break
    code = os.waitstatus_to_exitcode(how)
    _report(status, {"exit": {"code": code if code >= 0 else None,
                              "signal": -code if code < 0 else None}})


def main() -> int:
    status = int(sys.argv[1])
    os.set_inheritable(status, False)
    # TERM goes to the whole group: these two processes outlive it, to report the program's end.
    signal.signal(signal.SIGTERM, _ignore)
    line = sys.stdin.readline()
    if not line:
        return 1                    # the supervisor withdrew the job
    os.dup2(os.open(os.devnull, os.O_RDONLY), 0)
    job = json.loads(line)
    try:
        enter(job)
    except OSError as exc:
        _report(status, {"error": f"the user's namespaces cannot be joined: {exc}"})
        return 1
    pid = os.fork()
    if pid == 0:
        try:
            first_process(job, status)
        except OSError as exc:
            _report(status, {"error": f"the process namespace cannot be made: {exc}"})
        finally:
            os._exit(0)
    os.waitpid(pid, 0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
