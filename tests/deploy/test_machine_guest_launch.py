"""How the guest starts one program (deploy/machine/guest/supervisor/launch.py), in real namespaces of
this machine, and the control groups and the boot step beside it."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from machine_guest_builders import REPO

from machine.guest import boot  # isort: skip
from machine.guest.supervisor import cgroups  # isort: skip
from machine.guest.supervisor.wire import RefusedError  # isort: skip

NAMESPACES = ["unshare", "--user", "--map-root-user", "--mount", "--pid", "--fork", "--mount-proc"]
#: `launch` with its own mount namespace as the user's; the job comes on standard input. A user
#: namespace of one uid allows no change of the groups, so that one call is left out.
_DRIVER = """
import os, subprocess, sys
space = os.open("/proc/self/ns/mnt", os.O_RDONLY)
job = sys.stdin.readline().replace('"SPACE"', str(space))
reading, writing = os.pipe()
start = ("import os, sys; os.setgroups = lambda groups: None;"
         "from machine.guest.supervisor import launch; sys.exit(launch.main())")
proc = subprocess.Popen([sys.executable, "-c", start, str(writing)], stdin=subprocess.PIPE, pass_fds=(space, writing), text=True)
os.close(writing)
proc.communicate(job)
sys.stderr.write(os.fdopen(reading).read())
"""


def _namespaces_work() -> bool:
    try:
        return subprocess.run([*NAMESPACES, "true"], capture_output=True, check=False,
                              timeout=20).returncode == 0
    except OSError:
        return False


needs_namespaces = pytest.mark.skipif(not _namespaces_work(),
                                      reason="this kernel gives no user namespace")


def _launch(*argv: str, driver: str = _DRIVER, **changes: object) -> tuple[str, list[dict]]:
    """The program's output, and what `launch` reported of it."""
    job = {"space": "SPACE", "net": None, "uid": 0, "cwd": "/", "env": {"A": "b"},
           "argv": list(argv), **changes}
    done = subprocess.run([*NAMESPACES, sys.executable, "-c", driver], input=json.dumps(job) + "\n",
                          capture_output=True, text=True, check=False, timeout=30,
                          env={**os.environ, "PYTHONPATH": str(REPO / "deploy")})
    assert done.returncode == 0, done.stderr
    return done.stdout, [json.loads(line) for line in done.stderr.splitlines()]


@needs_namespaces
def test_a_program_sees_its_own_processes_alone_and_its_whole_environment():
    script = ("import os; print(sorted(p for p in os.listdir('/proc') if p.isdigit()));"
              "print(dict(os.environ)); print(os.getsid(0) == os.getpid());"
              "print([l for l in open('/proc/self/status') if l.startswith('NoNewPrivs')]);"
              "print([f for f in range(3, 20) if os.path.exists(f'/proc/self/fd/{f}')])")
    out, told = _launch(sys.executable, "-c", script)
    pids, env, leads, privileges, inherited = out.splitlines()
    assert inherited == "[]", "the supervisor's own descriptors"
    assert pids == "['1', '2']" and leads == "True" and "\\t1" in privileges
    assert eval(env).items() >= {"A": "b"}.items() and "PYTHONPATH" not in env  # noqa: S307 — ours
    assert told == [{"started": True}, {"exit": {"code": 0, "signal": None}}]


#: Joins a session keyring of its own, as systemd gives the supervisor one, and says which it is.
_IN_A_KEYRING = """
import ctypes
from machine.guest.supervisor.launch import KEYCTL
sys.stdout.write(f"{ctypes.CDLL(None).syscall(KEYCTL, 1, None)}\\n")
sys.stdout.flush()
"""


@needs_namespaces
def test_a_program_does_not_get_the_session_keyring_that_all_would_share():
    """Whoever holds it can read and write what is in it, whichever user that is."""
    from machine.guest.supervisor.launch import KEYCTL
    ask = f"import ctypes; print(ctypes.CDLL(None).syscall({KEYCTL}, 0, -3, 0))"
    out, _ = _launch(sys.executable, "-c", ask, driver="import sys" + _IN_A_KEYRING + _DRIVER)
    ours, its = map(int, out.split())
    assert ours > 0 and its > 0
    assert ours != its


@needs_namespaces
def test_what_a_program_leaves_behind_ends_with_it():
    """It holds the output open, so this returns only when it is gone."""
    out, told = _launch("/bin/sh", "-c", "setsid sleep 25 & echo done; exit 4")
    assert out == "done\n" and told[-1] == {"exit": {"code": 4, "signal": None}}


@needs_namespaces
def test_a_signal_that_ended_a_program_is_told_apart_from_a_code():
    _, told = _launch("/bin/sh", "-c", "kill -TERM $$")
    assert told[-1] == {"exit": {"code": None, "signal": signal.SIGTERM}}


@needs_namespaces
@pytest.mark.parametrize(("changes", "named"), [({"cwd": "/missing"}, "/missing"),
                                                ({"argv": ["/no/program"]}, "/no/program")])
def test_a_program_that_cannot_start_is_reported_with_the_reason(changes, named):
    _, [told] = _launch(*changes.pop("argv", ["/bin/true"]), **changes)
    assert named in told["error"]


def test_a_launch_whose_job_never_comes_does_nothing():
    reading, writing = os.pipe()
    done = subprocess.run([sys.executable, "-m", "machine.guest.supervisor.launch", str(writing)],
                          input=b"", pass_fds=(writing,), check=False, timeout=20,
                          env={**os.environ, "PYTHONPATH": str(REPO / "deploy")})
    os.close(writing)
    assert done.returncode == 1 and os.read(reading, 10) == b""
    os.close(reading)


# ---- control groups --------------------------------------------------------------------------------


def test_a_users_limits_are_set_before_it_runs_anything(tmp_path):
    limits = cgroups.Limits.of_guest(4096 * 2**20, 2)
    _group_files(tmp_path, u20000=("max", 0))
    group = cgroups.for_user(cgroups.Group(tmp_path), 20000, limits)
    written = {p.name: p.read_text() for p in group.path.iterdir()}
    assert group.path == tmp_path / "u20000"
    assert written == {"memory.max": str(3072 * 2**20), "memory.current": "0\n", "pids.max": "4096",
                       "cpu.max": "180000 100000"}


def _group_files(root: Path, **users: tuple[object, int]) -> None:
    """What the kernel says of each user's memory: its limit and what it holds."""
    for name, (limit, current) in users.items():
        (root / name).mkdir(exist_ok=True)
        (root / name / "memory.max").write_text(f"{limit}\n")
        (root / name / "memory.current").write_text(f"{current}\n")


def _memory_limits(root: Path) -> dict[str, float]:
    return {p.parent.name: float(p.read_text().replace("max", "inf"))
            for p in root.glob("u*/memory.max")}


def _held(root: Path, name: str) -> int:
    return int((root / name / "memory.current").read_text())


@pytest.mark.parametrize(("held", "refused"), [
    ([0, 0], 0), ([700, 0], 0), ([500, 200, 0], 0), ([440, 430, 0], 0), ([60] * 6, 0),
    ([750, 125, 0], 1)])
def test_the_users_limits_never_add_up_to_more_than_the_guest_can_give(tmp_path, monkeypatch, held,
                                                                       refused):
    """Then no user can make the kernel kill another's process, or one of the system's."""
    monkeypatch.setattr(cgroups.Group, "remove", lambda self: shutil.rmtree(self.path))
    limits = cgroups.Limits.of_guest(1000, 2)
    turned_away = 0
    for at, holds in enumerate(held):
        _group_files(tmp_path, **{f"u{at}": ("max", 0)})
        before = {name: _held(tmp_path, name) for name in _memory_limits(tmp_path)}
        try:
            cgroups.for_user(cgroups.Group(tmp_path), at, limits)
        except RefusedError:
            turned_away += 1
        now = _memory_limits(tmp_path)
        assert sum(now.values()) <= 875, now
        assert all(now[name] >= size for name, size in before.items() if name in now), (
            "a log-in took memory that another user's programs hold")
        if f"u{at}" in now:
            _group_files(tmp_path, **{f"u{at}": (int(now[f"u{at}"]), int(min(holds, now[f"u{at}"])))})
    assert turned_away == refused


def test_a_user_that_let_go_of_its_memory_leaves_it_to_the_others(tmp_path):
    limits = cgroups.Limits.of_guest(1600, 2)
    root = cgroups.Group(tmp_path)
    _group_files(tmp_path, u1=(1200, 1000), u2=("max", 0))
    cgroups.share_memory(root, limits)
    assert _memory_limits(tmp_path) == {"u1": 1100, "u2": 300}
    assert (tmp_path / "u1" / "memory.reclaim").read_text() == "300", "its cached files go first"
    (tmp_path / "u1" / "memory.current").write_text("90")
    cgroups.share_memory(root, limits)
    assert _memory_limits(tmp_path) == {"u1": 700, "u2": 700}


def test_a_group_ends_with_all_that_is_below_it(tmp_path):
    group = cgroups.Group(tmp_path / "u")
    group.path.mkdir()
    (group.path / "cgroup.events").write_text("populated 1\nfrozen 0\n")
    below = group.child("command-1")
    sleeper = subprocess.Popen(["sleep", "60"])
    (below.path / "cgroup.procs").write_text("")
    below.add(sleeper.pid)
    assert group.pids() == [sleeper.pid]
    group.terminate()
    assert sleeper.wait(10) == -signal.SIGTERM
    group.terminate()                       # a process that is gone meanwhile is no error
    group.kill()
    assert (group.path / "cgroup.kill").read_text() == "1"
    assert not group.wait_empty(0.05)
    (group.path / "cgroup.events").write_text("populated 0\nfrozen 0\n")
    assert group.wait_empty(0)
    for file in (*below.path.iterdir(), *group.path.glob("cgroup.*")):
        file.unlink()
    group.remove()
    assert not group.path.exists()
    group.remove()


def test_a_user_whose_files_are_slow_to_leave_memory_holds_nobody_up(tmp_path, monkeypatch):
    """Everybody's log-in and next command wait for the division."""
    monkeypatch.setattr(cgroups, "RECLAIM_S", 0.2)
    wrote = cgroups.Group.write

    def slow(self, name, value):
        time.sleep(0.05 if name == "memory.reclaim" else 0)
        wrote(self, name, value)

    monkeypatch.setattr(cgroups.Group, "write", slow)
    _group_files(tmp_path, u1=(12 * 2**30, 12 * 2**30), u2=("max", 0))
    began = time.monotonic()
    cgroups.share_memory(cgroups.Group(tmp_path), cgroups.Limits.of_guest(16 * 2**30, 2))
    assert time.monotonic() - began < 2
    assert sum(_memory_limits(tmp_path).values()) <= 14 * 2**30


# ---- the boot step ---------------------------------------------------------------------------------

_WORDS = ("console=ttyS0 quiet init_on_free=1 rsched.commands=192.0.2.2/30,192.0.2.1 "
          "rsched.screens=192.0.2.6/30,192.0.2.5 rsched.tz=Europe/Berlin\n")


def test_the_boot_reads_its_identity_from_the_kernel_command_line():
    told = boot.identity(_WORDS)
    assert told == boot.Identity(boot.Link("192.0.2.2/30", "192.0.2.1"),
                                 boot.Link("192.0.2.6/30", "192.0.2.5"), "Europe/Berlin")
    with pytest.raises(ValueError, match=r"rsched\.screens"):
        boot.identity("rsched.commands=192.0.2.2/30,192.0.2.1")


def test_the_screens_link_lies_in_a_network_of_its_own():
    told = boot.identity(_WORDS)
    commands = boot.link_commands("eth0", told.commands)
    screens = boot.link_commands("eth1", told.screens, boot.SCREENS)
    assert not any("netns" in argv or "-n" in argv for argv in commands)
    assert screens[0] == ["ip", "link", "set", "eth1", "netns", "screens"]
    assert all(argv[:3] == ["ip", "-n", "screens"] for argv in screens[1:])
    assert screens[-1][3:] == ["route", "replace", "default", "via", "192.0.2.5", "dev", "eth1"]


def test_a_link_is_known_by_its_hardware_address(tmp_path):
    for name, mac in (("eth0", boot.SCREENS_MAC), ("eth1", boot.COMMANDS_MAC.upper()), ("lo", "00")):
        (tmp_path / name).mkdir()
        (tmp_path / name / "address").write_text(f"{mac}\n")
    assert boot.device_of(boot.COMMANDS_MAC, tmp_path) == "eth1"
    assert boot.device_of(boot.SCREENS_MAC, tmp_path) == "eth0"
    assert boot.device_of("52:54:00:00:00:00", tmp_path) is None
