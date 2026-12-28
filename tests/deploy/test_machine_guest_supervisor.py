"""The guest's supervisor (deploy/machine/guest/supervisor) as the broker meets it: every request of
deploy/machine/PROTOCOL.md over a real socket, with the parts that need root stood in for."""

from __future__ import annotations

import errno
import os
import socket
import sys
import threading
import time
from contextlib import nullcontext
from pathlib import Path

import pytest

import machine_guest_builders
from machine_guest_builders import ADDRESSES, UID, frames, output, running_guest, until

from machine.guest.supervisor import namespace, server, system, users  # isort: skip
from machine.guest.supervisor.wire import RefusedError  # isort: skip

PROTOCOL = Path(__file__).resolve().parents[2] / "deploy" / "machine" / "PROTOCOL.md"


@pytest.fixture
def guest(tmp_path):
    with running_guest(tmp_path) as made:
        yield made


# ---- requests ------------------------------------------------------------------------------------


def test_hello_answers_only_when_users_can_be_logged_in(guest):
    assert guest.ask("hello") == {"ok": True, "protocol": 1}
    guest.system.unready = "the guest's kernel has Landlock ABI 2, and 4 is needed"
    assert "ABI 2" in guest.refusal("hello")


@pytest.mark.parametrize(("request_", "named"), [
    ({"op": "reboot"}, "reboot"), ({"op": ["login"]}, "login"), ({}, "None"),
    ({"op": "hello", "extra": 1}, "extra"), ({"op": "end_user"}, "uid"),
    ({"op": "end_user", "uid": True}, "uid"), ({"op": "set_clock", "time": float("nan")}, "time"),
    ({"op": "login", "uid": UID, "user": "u", "home": "/a/../b", "disk": "d"}, "home"),
    ({"op": "login", "uid": UID, "user": "u", "home": "/b", "disk": "../vda",
      **ADDRESSES}, "../vda"),
    ({"op": "run", "uid": UID, "argv": [], "cwd": "/", "env": {}, "spec": {}}, "argv")])
def test_a_request_of_another_shape_is_refused_by_name(guest, request_, named):
    with guest.open(request_) as sock:
        [reply] = frames(sock)
    assert reply["error"]["code"] == "refused" and named in reply["error"]["message"]


@pytest.mark.parametrize("raw", [b"no json\n", b"[1]\n"])
def test_what_is_no_message_is_refused(guest, raw):
    with guest.open(raw) as sock:
        assert "error" in frames(sock)[0]


def test_the_clock_is_set_to_the_hosts(guest):
    assert guest.ask("set_clock", time=1767225600.5) == {"ok": True}
    assert guest.system.jobs == [("system", "set_clock", 1767225600.5)]


def test_only_the_host_is_served_on_the_brokers_door():
    """A program in the guest can open a vsock connection too, and this door runs anything."""
    assert server.from_host((2, 1234))
    assert not server.from_host((3, 1234)) and not server.from_host((1, 1234))
    assert not server.from_host("")
    ours, theirs = socket.socketpair()
    listener = type("L", (), {"answers": iter([(theirs, (3, 5))]),
                              "accept": lambda self: next(self.answers, None) or self.end(),
                              "end": lambda self: (_ for _ in ()).throw(OSError)})()
    server.serve(listener, lambda _c: pytest.fail("it was served"), admits=server.from_host)
    assert ours.recv(1) == b""
    ours.close()


def test_a_door_outlives_a_connection_it_could_not_accept():
    """A supervisor short of descriptors for a moment must not end the machine for everybody."""
    ours, theirs = socket.socketpair()
    answers = iter([OSError(errno.EMFILE, "too many open files"), (theirs, ""),
                    OSError(errno.EBADF, "closed")])

    def accept(_self):
        if isinstance(answer := next(answers), OSError):
            raise answer
        return answer

    server.serve(type("L", (), {"accept": accept})(), lambda c: c.send({"served": True}))
    assert frames(ours) == [{"served": True}]
    ours.close()


@pytest.mark.parametrize("asks", [
    lambda: system.Space.open("open_screen", 0.3),
    lambda: system.Space(os.open(os.devnull, os.O_RDONLY)).do("unmount_tree")])
def test_a_change_of_the_file_system_that_hangs_is_refused_in_time(monkeypatch, asks):
    """The broker gives a silent supervisor up, and everybody in the machine with it."""
    monkeypatch.setattr(system, "_own", lambda _module: ["/bin/sleep", "60"])
    monkeypatch.setattr(system, "_JOB_TIMEOUT_S", 0.3)
    began = time.monotonic()
    with pytest.raises(RefusedError, match=r"0\.3 s"):
        asks()
    assert time.monotonic() - began < 10


def test_a_helper_that_cannot_be_killed_holds_up_nobody(monkeypatch):
    """One in the middle of a long system call ends only after it: removing a file in a million
    pieces is one, and the file is the user's."""
    monkeypatch.setattr(system, "_own", lambda _module: ["/bin/sleep", "8"])
    monkeypatch.setattr(system.subprocess.Popen, "kill", lambda _self: None)
    began = time.monotonic()
    with pytest.raises(RefusedError, match=r"0\.3 s"):
        system.Space.open("open_screen", 0.3)
    assert time.monotonic() - began < 5


# ---- a user's life -------------------------------------------------------------------------------


def test_a_user_comes_and_goes_in_the_one_order_that_holds(guest):
    guest.login(paths=("/srv/a",))
    for op in ("end_user", "unmount_tree", "logoff"):
        assert guest.ask(op, uid=UID) == {"ok": True}
    assert guest.system.did() == ["add_account", "add_networks", "open", "mount_tree", "unmount_tree", "close",
                                  "release", "remove_account"]
    assert "not logged in" in guest.refusal("end_user", uid=UID)
    guest.login()


@pytest.mark.parametrize(("fails", "why"), [("open commands", "disk"), ("add_networks", "ip failed")])
def test_a_log_in_that_fails_leaves_nothing_and_can_be_repeated(guest, fails, why):
    guest.system.fail = {fails}
    assert why in guest.refusal("login", uid=UID, user="u", home="/home/operator", disk="d",
                                **ADDRESSES)
    assert guest.system.did("system") == ["add_account", "add_networks", "remove_account"]
    guest.system.fail = set()
    guest.login()
    assert "already" in guest.refusal("login", uid=UID, user="u", home="/home/operator", disk="d",
                                      **ADDRESSES)


def test_a_log_off_waits_for_the_folders_and_the_processes(guest):
    guest.login(paths=("/srv/a",))
    assert "folders" in guest.refusal("logoff", uid=UID)
    guest.system.fail = {"unmount_tree"}
    assert "busy" in guest.refusal("unmount_tree", uid=UID)
    assert "folders" in guest.refusal("logoff", uid=UID), "a busy folder was forgotten"
    guest.system.fail = set()
    guest.ask("unmount_tree", uid=UID)
    with guest.command("sleep", "60"):
        until(guest.users.get(UID).group.pids)
        assert "processes" in guest.refusal("logoff", uid=UID)
        guest.ask("end_user", uid=UID)
        assert guest.ask("logoff", uid=UID) == {"ok": True}


def test_the_folders_change_by_what_came_and_what_went(guest):
    guest.login(paths=("/srv/a", "/srv/b", "/srv/b/inner"))
    [(_, _, mounted)] = [j for j in guest.system.jobs if j[1] == "mount_tree"]
    assert mounted["paths"] == ["/srv/a", "/srv/b"], "what lies in a mounted folder comes with it"
    guest.system.jobs.clear()
    guest.ask("update_tree", uid=UID, paths=["/srv/b", "/srv/c"])
    assert [(name, d["paths"]) for _, name, d in guest.system.jobs] == [
        ("take_away", ["/srv/a", "/srv/b/inner"]), ("bind_tree", ["/srv/c"])]
    assert guest.system.jobs[0][2]["ids"] == [100]
    guest.system.jobs.clear()
    guest.ask("update_tree", uid=UID, paths=["/srv/b", "/srv/c"])
    assert guest.system.jobs == []


@pytest.mark.parametrize("above", ["", "/.."])
def test_nothing_is_mounted_over_the_home(guest, above):
    guest.login()
    path = str((guest.system.base / "home").parent) if above else str(guest.system.base / "home")
    assert "home" in guest.refusal("mount_tree", uid=UID, tag="t", paths=[path])


def test_only_the_topmost_folders_are_mounted():
    assert users.tops(["/a/b/c", "/a/b", "/ab", "/a/bc"]) == {"/a/b", "/ab", "/a/bc"}


# ---- commands ------------------------------------------------------------------------------------


def test_a_command_gives_its_output_and_its_code(guest):
    guest.login()
    code = "import os,sys; print(os.environ['A'], os.getcwd()); sys.stderr.write('e'); sys.exit(3)"
    with guest.command(sys.executable, "-c", code, env={"A": "secret"}) as sock:
        found = frames(sock)
    assert found[0] == {"started": True} and found[-1] == {"exit": {"code": 3, "signal": None}}
    assert output(found, "stdout").decode() == f"secret {guest.system.base}\n"
    assert output(found, "stderr") == b"e"


def test_a_command_may_work_in_the_root_folder(guest):
    """No folder of a user may be the root, and yet a command may stand in it."""
    guest.login()
    with guest.command("pwd", cwd="/") as sock:
        assert output(frames(sock), "stdout") == b"/\n"
    assert "paths" in guest.refusal("mount_tree", uid=UID, tag="t", paths=["/"])


def test_much_output_arrives_whole_in_small_frames(guest):
    guest.login()
    with guest.command(sys.executable, "-c", "print('x' * 1_000_000, end='')") as sock:
        found = frames(sock)
    assert output(found, "stdout") == b"x" * 1_000_000
    assert max(len(f["stdout"]) for f in found if "stdout" in f) <= 88_000


def test_a_command_runs_under_the_landlock_spec_it_came_with(guest, tmp_path_factory):
    guest.login()
    outside = tmp_path_factory.mktemp("outside") / "a"
    code = f"open({str(guest.system.base / 'in')!r}, 'w'); open({str(outside)!r}, 'w')"
    with guest.command(sys.executable, "-c", code) as sock:
        found = frames(sock)
    assert b"PermissionError" in output(found, "stderr") and not outside.exists()
    assert (guest.system.base / "in").exists()


def test_a_jail_that_cannot_close_runs_nothing(guest):
    guest.login()
    with guest.command("touch", str(guest.system.base / "ran"), spec={"rw": 5}) as sock:
        found = frames(sock)
    assert found[-1]["exit"]["code"] != 0 and not (guest.system.base / "ran").exists()


def test_a_command_that_cannot_start_is_a_refusal_and_never_started(guest):
    guest.login()
    with guest.command("true", cwd="/no/such/folder") as sock:
        [reply] = frames(sock)
    assert "/no/such/folder" in reply["error"]["message"]


def test_term_reaches_the_command_and_its_children(guest):
    guest.login()
    marker = guest.system.base / "asked"
    script = f"trap 'touch {marker}; exit 5' TERM; sleep 60 & wait"
    with guest.command("bash", "-c", script) as sock:
        until(lambda: len(guest.users.get(UID).group.pids()) >= 4)
        time.sleep(0.3)
        sock.sendall(b'{"signal": "TERM"}\n')
        found = frames(sock)
    assert found[-1] == {"exit": {"code": 5, "signal": None}} and marker.exists()


@pytest.mark.parametrize("ends", ["KILL", "close", "nonsense"])
def test_a_command_is_killed_by_order_and_with_its_connection(guest, ends):
    guest.login()
    group = guest.users.get(UID).group
    with guest.command("bash", "-c", "trap '' TERM; sleep 60 & wait; sleep 60") as sock:
        until(lambda: len(group.pids()) >= 4)
        if ends == "close":
            sock.shutdown(socket.SHUT_RDWR)
        else:
            sock.sendall(b'{"signal": "KILL"}\n' if ends == "KILL" else b'{"signal": "HUP"}\n')
            assert frames(sock)[-1] == {"exit": {"code": None, "signal": 9}}
    assert group.wait_empty(5)
    until(lambda: all(child.removed for child in group.children))


def test_nothing_starts_as_a_user_whose_end_has_begun(guest, monkeypatch):
    monkeypatch.setattr(users, "TERM_GRACE_S", 0.5)
    guest.login()
    with guest.command("bash", "-c", "trap '' TERM; while true; do sleep 1; done") as sock:
        until(lambda: len(guest.users.get(UID).group.pids()) >= 4)
        assert guest.ask("end_user", uid=UID) == {"ok": True}
        assert frames(sock)[-1] == {"exit": {"code": None, "signal": 9}}
    with guest.command("true") as sock:
        assert "logged off" in frames(sock)[0]["error"]["message"]


def test_a_command_that_is_slow_to_begin_does_not_hold_up_the_end_of_its_user(guest, monkeypatch):
    """What starts it runs within the user's limits, and a thousand busy processes leave it hardly
    any time. Its job, when it is long, has not been taken by then."""
    monkeypatch.setattr(machine_guest_builders, "_LAUNCH", "import time; time.sleep(30)")
    guest.login()
    with guest.command("true", "x" * 500_000):
        until(guest.users.get(UID).group.pids)
        time.sleep(0.3)
        began = time.monotonic()
        assert guest.ask("end_user", uid=UID) == {"ok": True}
        assert time.monotonic() - began < 15


def test_two_users_do_not_wait_for_each_other(guest):
    """A log-in waits for a disk; another user's command does not."""
    guest.login()
    slow = guest.system.commands_space
    entered, leave = threading.Event(), threading.Event()

    def waits(uid, home, disk):
        entered.set()
        leave.wait(10)
        return slow(uid, home, disk)

    guest.system.commands_space = waits
    with guest.open({"op": "login", "uid": UID + 1, "user": "b", "home": "/home/operator",
                     "disk": "d", **ADDRESSES}) as pending:
        assert entered.wait(10)
        with guest.command("true") as sock:
            assert frames(sock)[-1]["exit"]["code"] == 0
        assert "not logged in" in guest.refusal("end_user", uid=UID + 1)
        leave.set()
        assert frames(pending) == [{"ok": True}]


def test_every_request_of_the_protocol_is_served():
    text = PROTOCOL.read_text(encoding="utf-8")
    section = text[text.index("## Broker → supervisor"):text.index("## Broker → root helper")]
    assert {op for op in server.OPERATIONS if f'"op": "{op}"' in section} == set(server.OPERATIONS)
    assert section.count('{"op": "') == len(server.OPERATIONS)


def test_a_home_disk_that_was_somebody_elses_becomes_the_users_whole(tmp_path, monkeypatch):
    """A disk keeps the numbers it was written under, so one from before this machine holds files its
    user could not even read. Its root goes last: a hand-over cut short is then done again."""
    home = tmp_path / "home"
    (home / "docs").mkdir(parents=True)
    (home / "docs" / "letter.txt").write_text("kept", encoding="utf-8")
    (home / "link").symlink_to("/etc/passwd")
    given: list[tuple[str, int, bool]] = []
    monkeypatch.setattr(namespace.os, "chown", lambda name, uid, _gid, *, follow_symlinks=True, **_at:
                        given.append((str(name), uid, follow_symlinks)))
    for name in ("mount", "propagate"):
        monkeypatch.setattr(namespace.mounts, name, lambda *_a: None)
    monkeypatch.setattr(namespace.mounts, "folder", lambda *_a, **_k: nullcontext(0))
    monkeypatch.setattr(namespace, "_scratch", lambda *_a: None)
    job = {"uid": home.stat().st_uid + 1, "home": str(home), "disk": str(tmp_path)}
    namespace._home(job, "tmp")
    assert [name for name, _uid, _follow in given] == ["letter.txt", "docs", "link", str(home)]
    assert {uid for _name, uid, _follow in given} == {job["uid"]}
    assert not any(follow for _name, _uid, follow in given[:-1])
    given.clear()
    namespace._home({**job, "uid": home.stat().st_uid}, "tmp")
    assert not given
