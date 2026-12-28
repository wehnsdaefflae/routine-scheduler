"""The screens of the guest's supervisor (deploy/machine/guest/supervisor): how one opens and ends,
and the door at which a user's own programs ask for the run's folders to be shown on it."""

from __future__ import annotations

import json
import os
import sys
import threading
import time

import pytest

import machine_guest_builders
from machine_guest_builders import UID, frames, running_guest, until

from machine.guest.supervisor import screens, server  # isort: skip
from machine.guest.supervisor.wire import RefusedError  # isort: skip


@pytest.fixture
def guest(tmp_path):
    with running_guest(tmp_path) as made:
        yield made


#: A session that opens both sockets, greets on the first and echoes, then waits.
_SESSION = """#!{python}
import os, socket, threading, time
def serve(path, greeting):
    s = socket.socket(socket.AF_UNIX); s.bind(path); s.listen()
    while True:
        c, _ = s.accept()
        def talk(c=c):
            try:
                c.sendall(greeting)
                while data := c.recv(100): c.sendall(data.upper())
            except OSError: pass
        threading.Thread(target=talk, daemon=True).start()
threading.Thread(target=serve, args=({agent!r}, b""), daemon=True).start()
serve({vnc!r}, b"RFB 003.008\\n")
"""


@pytest.fixture
def session(guest, monkeypatch):
    """The session's script replaced by one that needs no X."""
    vnc, agent = guest.system.screen_sockets(UID)
    script = guest.system.base / "session"

    def write(text: str = _SESSION) -> None:
        script.write_text(text.format(python=sys.executable, vnc=str(vnc), agent=str(agent)))
        script.chmod(0o755)

    write()
    monkeypatch.setattr(screens, "SESSION", str(script))
    return write


def test_a_screen_opens_carries_its_picture_and_closes(guest, session, monkeypatch):
    guest.login()
    assert guest.ask("start_screen", uid=UID) == {"ok": True, "started": True}
    monkeypatch.setattr(screens, "_wait_until_open", lambda *_: pytest.fail("it was probed again"))
    assert guest.ask("start_screen", uid=UID) == {"ok": True, "started": False}
    assert guest.system.did("screen") == ["open"]
    with guest.open(b'{"op": "connect_screen", "uid": %d}\nearly' % UID) as sock:
        stream = sock.makefile("rb")
        assert stream.readline() == b'{"ok":true}\n'
        assert stream.readline() == b"RFB 003.008\n"
        assert stream.read(5) == b"EARLY"
        sock.sendall(b"more")
        assert stream.read(4) == b"MORE"
        assert guest.ask("stop_screen", uid=UID) == {"ok": True}
        assert stream.read() == b"", "the picture's connection ends with the screen"
        stream.close()
    assert guest.system.did("screen") == ["open", "close", "release"]
    assert "no screen" in guest.refusal("connect_screen", uid=UID)
    assert guest.ask("stop_screen", uid=UID) == {"ok": True}


def test_a_session_that_does_not_come_up_is_refused_and_leaves_nothing(guest, session):
    guest.login()
    session("#!{python}\n")
    assert "session ended" in guest.refusal("start_screen", uid=UID)
    assert guest.system.did("screen") == ["open", "close", "release"]
    session()
    assert guest.ask("start_screen", uid=UID) == {"ok": True, "started": True}


def test_a_screen_that_is_slow_to_accept_is_given_up_at_its_first_moment_past_the_limit(
        guest, session, monkeypatch):
    guest.login()
    guest.ask("start_screen", uid=UID)
    tried = []
    connect = screens._connect
    monkeypatch.setattr(screens, "_connect", lambda path: tried.append(path) or connect(path))
    with pytest.raises(RefusedError, match="did not open within"):
        screens._wait_until_open(guest.users.get(UID).screen, time.monotonic() - 1)
    assert len(tried) == 1, "each further socket may take as long again"


def test_the_folders_can_change_while_a_screen_is_still_opening(guest, session):
    """Another command of the run brings its folders, and must not wait for the screen."""
    session("#!{python}\nimport time; time.sleep(60)\n")
    guest.login(paths=("/srv/a",))
    with guest.open({"op": "start_screen", "uid": UID}) as pending:
        until(lambda: guest.users.get(UID).screen)
        began = time.monotonic()
        assert guest.ask("update_tree", uid=UID, paths=["/srv/b"]) == {"ok": True}
        assert guest.ask("stop_screen", uid=UID) == {"ok": True}
        assert "session ended" in frames(pending)[0]["error"]["message"]
        assert time.monotonic() - began < 20
    assert guest.system.did("screen") == ["open", "close", "release"]


def test_the_folders_can_change_while_a_sessions_start_is_not_even_reported(guest, session,
                                                                            monkeypatch):
    monkeypatch.setattr(machine_guest_builders, "_LAUNCH", "import time; time.sleep(30)")
    guest.login(paths=("/srv/a",))
    with guest.open({"op": "start_screen", "uid": UID}) as pending:
        until(guest.users.get(UID).group.pids)
        time.sleep(0.3)
        began = time.monotonic()
        assert guest.ask("update_tree", uid=UID, paths=["/srv/b"]) == {"ok": True}
        assert time.monotonic() - began < 5
        assert guest.ask("end_user", uid=UID) == {"ok": True}
        assert "ended" in frames(pending)[0]["error"]["message"]


def test_a_session_that_dies_leaves_nothing_in_use(guest, session):
    guest.login()
    guest.ask("start_screen", uid=UID)
    guest.users.get(UID).screen.group.kill()
    until(lambda: "release" in guest.system.did("screen"))
    assert guest.ask("start_screen", uid=UID) == {"ok": True, "started": True}


def test_the_end_of_a_user_closes_its_screen_before_its_folders(guest, session):
    guest.login(paths=("/srv/a",))
    guest.ask("start_screen", uid=UID)
    assert "screen" in guest.refusal("unmount_tree", uid=UID)
    for op in ("end_user", "unmount_tree", "logoff"):
        assert guest.ask(op, uid=UID) == {"ok": True}, op
    assert guest.system.did()[-6:] == ["close", "release", "unmount_tree", "close", "release",
                                       "remove_account"]


def _door(guest, **request) -> dict:
    with guest.open(request, guest.door) as sock, sock.makefile("rb") as stream:
        return json.loads(stream.readline())


def test_a_screen_is_shown_the_runs_folders_and_no_other(guest, session, monkeypatch):
    monkeypatch.setattr(server, "_peer_uid", lambda _sock: UID)
    guest.login(paths=("/srv/a", "/srv/b"))
    ask = {"op": "show", "rw": False, "name": ""}
    assert "no screen" in _door(guest, path="/srv/a", **ask)["error"]["message"]
    guest.ask("start_screen", uid=UID)
    assert _door(guest, path="/srv/a/Data Set", **ask) ["name"] == "data-set"
    assert _door(guest, path="/srv/a/Data Set", **ask)["name"] == "data-set", "shown once"
    assert "unmount it first" in _door(guest, path="/srv/a/Data Set", **{**ask, "rw": True}
                                       )["error"]["message"]
    assert _door(guest, path="/srv/b", **{**ask, "name": "data-set"})["name"] == "data-set-2"
    for outside in ("/srv/abc", "/etc", "/srv"):
        assert "folders" in _door(guest, path=outside, **ask)["error"]["message"], outside
    assert "absolute path" in _door(guest, path="/srv/a/../../etc", **ask)["error"]["message"]
    shares = _door(guest, op="shown")["shares"]
    assert [(s["name"], s["path"], s["rw"]) for s in shares] == [
        ("data-set", "/srv/a/Data Set", False), ("data-set-2", "/srv/b", False)]
    assert shares[0]["guest_path"] == f"{guest.system.base}/home/mnt/data-set"
    guest.ask("update_tree", uid=UID, paths=["/srv/a"])
    assert [s["name"] for s in _door(guest, op="shown")["shares"]] == ["data-set"]
    assert _door(guest, op="hide", name="data-set") == {"ok": True, "shares": []}
    assert "data-set" in _door(guest, op="hide", name="data-set")["error"]["message"]


def test_what_a_user_had_shown_leaves_in_one_step_and_is_limited(guest, session, monkeypatch):
    """The broker waits for the change of the folders, and gives up the machine with everybody in it
    when that takes too long: a user must not decide how long it is."""
    monkeypatch.setattr(server, "_peer_uid", lambda _sock: UID)
    guest.login(paths=("/srv/a", "/srv/b"))
    guest.ask("start_screen", uid=UID)
    ask = {"op": "show", "rw": False, "name": ""}
    for number in range(screens.SHOWN_MAX):
        assert "error" not in _door(guest, path=f"/srv/a/{number}", **ask)
    assert "unmount one" in _door(guest, path="/srv/a/more", **ask)["error"]["message"]
    guest.system.jobs.clear()
    guest.ask("update_tree", uid=UID, paths=["/srv/b"])
    assert guest.system.did("screen") == ["hide"]
    assert _door(guest, op="shown")["shares"] == []


def test_a_users_program_never_stands_in_the_brokers_way(guest, session, monkeypatch):
    """What it asks at the door waits for no change and goes before none."""
    monkeypatch.setattr(server, "_peer_uid", lambda _sock: UID)
    guest.login(paths=("/srv/a",))
    guest.ask("start_screen", uid=UID)
    with guest.users.get(UID).changing:
        assert "try again" in _door(guest, op="shown")["error"]["message"]
    assert _door(guest, op="shown")["shares"] == []
    showing, leave = threading.Event(), threading.Event()
    space = guest.users.get(UID).screen.space

    def slow(_job, **_details):
        showing.set()
        leave.wait(10)
        return {"ok": True, "mount": 1}

    monkeypatch.setattr(space, "do", slow)
    with guest.open({"op": "show", "path": "/srv/a", "rw": False, "name": ""}, guest.door) as first:
        assert showing.wait(10)
        with guest.open({"op": "update_tree", "uid": UID, "paths": ["/srv/a"]}) as change:
            until(lambda: guest.users.get(UID).changing.asked)
            assert "try again" in _door(guest, op="shown")["error"]["message"]
            leave.set()
            assert frames(change) == [{"ok": True}]
        assert frames(first)[0]["ok"] is True


def test_the_door_knows_its_caller_by_the_kernels_word(guest):
    """This test's own uid is logged in nowhere, whatever it says."""
    guest.login()
    reply = _door(guest, op="shown", uid=UID)
    assert f"user {os.getuid()} is not logged in" in reply["error"]["message"]


def test_one_user_cannot_fill_the_screens_door(guest, monkeypatch):
    monkeypatch.setattr(server, "_peer_uid", lambda _sock: UID)
    monkeypatch.setattr(server, "DOOR_IDLE_S", 1.0)
    guest.login()
    idle = [guest.open(b"", guest.door) for _ in range(server.DOOR_CONNECTIONS)]
    until(lambda: "open already" in _door(guest, op="shown")["error"]["message"])
    for sock in idle:
        assert "timed out" in frames(sock)[0]["error"]["message"]
        sock.close()
    until(lambda: "no screen" in _door(guest, op="shown")["error"]["message"])


@pytest.mark.parametrize(("sent", "said"), [
    (b'{"op": "shown", "x": [' + b"[]," * 12_000, "longer than"),
    (b"[" * 20_000 + b"\n", "not JSON"),
    (b'{"op": "show", "rw": false, "name": "", "path": "/srv/a/\\ud800"}\n', "absolute path")])
def test_what_a_user_sends_costs_the_supervisor_neither_memory_nor_its_log(guest, session, capfd,
                                                                         monkeypatch, sent, said):
    """The supervisor's memory is nobody's share, and its log is a file on the host."""
    monkeypatch.setattr(server, "_peer_uid", lambda _sock: UID)
    guest.login(paths=("/srv/a",))
    guest.ask("start_screen", uid=UID)
    with guest.open(sent, guest.door) as sock:
        assert said in frames(sock)[0]["error"]["message"]
    assert guest.system.did("screen") == ["open"]
    assert capfd.readouterr().err == ""


def test_a_link_in_the_sockets_place_is_not_followed(guest, tmp_path):
    """The folder is the user's: the operator's keystrokes must not reach another socket."""
    listener = server.listen_unix(tmp_path / "other", 0o600)
    (tmp_path / "link").symlink_to(tmp_path / "other")
    screens._connect(tmp_path / "other").close()
    with pytest.raises(OSError, match=r".") as refused:
        screens._connect(tmp_path / "link")
    assert not isinstance(refused.value, FileNotFoundError)
    listener.close()
