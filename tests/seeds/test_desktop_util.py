"""The `desktop` util (`util-seed/utils/desktop`) against an agent on a real Unix socket: driven from
inside the jail a run's commands get, and what it says when no answer comes. Every command's round
trip is its own `--selftest`."""

from __future__ import annotations

import os
import shutil
import socket
import sys
import tempfile
import threading
from pathlib import Path

import pytest

from jail_builders import close_tmp, needs_landlock
from rsched.core.paths import repo_root
from rsched.execution.process import Jailed, run_jailed
from rsched.sandbox import sandbox
from rsched.utils.header import parse_header
from sealed_routines import granted, sealed_world
from seed_utils import load_seed_util

SOURCE = repo_root() / "util-seed" / "utils" / "desktop" / "main.py"


@pytest.fixture
def desktop(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("RSCHED_UTIL_TIMEOUT_S", raising=False)
    return load_seed_util("desktop")


@pytest.fixture
def socket_path(monkeypatch, desktop):
    """Where this test's agent listens: outside every folder a jail opens, and short, because a
    socket's whole path may be 107 bytes at most."""
    with tempfile.TemporaryDirectory(prefix="desk-") as directory:
        path = f"{directory}/agent.sock"
        monkeypatch.setenv(desktop.SOCKET_VAR, path)
        monkeypatch.setenv(desktop.DOOR_VAR, f"{directory}/door.sock")
        yield path


@pytest.fixture
def agent(desktop, socket_path):
    fake = desktop._FakeDesktop(socket_path, os.environ[desktop.DOOR_VAR])
    yield fake
    fake.close()


@pytest.fixture
def jailed(tmp_path, make_routine, monkeypatch, socket_path):
    """`(the routine's directory, run)`: `run` drives the util as a run of that routine does, in
    the jail its header asks for, from the routine's own sealed directory."""
    own, _other, server = sealed_world(tmp_path, make_routine, monkeypatch)
    close_tmp(monkeypatch, readable=False)
    script = server.libraries_home / "utils" / "desktop" / "main.py"
    script.parent.mkdir()
    shutil.copy(SOURCE, script)
    header = parse_header(SOURCE.read_text(encoding="utf-8"))
    assert header["secrets"] == [] and header["net"] == "none" and header["fs_roots"]
    ctx = granted(own, server)

    def run(*argv: str) -> Jailed:
        cmd = sandbox.wrap([sys.executable, str(script), *argv],
                           policy=sandbox.policy_for_ctx(ctx),
                           libraries_home=server.libraries_home, net=False, fs_roots=True,
                           fs_paths=())
        assert "--" in cmd, "the command must run behind the jail's wrapper"
        return run_jailed(cmd, env=dict(os.environ), cwd=own, timeout=60, config_seal=own)

    return own, run


@needs_landlock
def test_a_jailed_run_drives_its_screen_and_is_known_by_its_uid(jailed, agent):
    """The routine's own directory takes no new file from a jailed command, so nothing the util
    does may depend on making one there."""
    own, run = jailed
    before = sorted(p.name for p in own.iterdir())

    status = run("status")
    assert status.returncode == 0, status.stderr
    assert "screen open: 1280x800" in status.stdout
    clicked = run("click", "--el", "1")
    assert clicked.returncode == 0, clicked.stderr
    assert (own / "state" / "desktop-view.png").read_bytes().startswith(b"\x89PNG")

    assert agent.callers == [os.getuid()] * 2
    assert sorted(p.name for p in own.iterdir()) == before
    refused = run("click", "1", "2", "--out", "view.png")
    assert refused.returncode == 2, "the directory's root is sealed"
    assert "did what was asked, but its answer cannot be written to view.png" in refused.stderr


@needs_landlock
def test_a_jailed_run_mounts_the_folders_it_can_read(jailed, agent):
    own, run = jailed
    mounted = run("mount", "artifacts", "--rw")
    assert mounted.returncode == 0, mounted.stderr
    assert agent.last == {"path": str(own / "artifacts"), "rw": True, "name": ""}
    assert not list((own / "artifacts").iterdir())

    asked = len(agent.seen)
    sealed = run("mount", ".", "--rw")
    assert sealed.returncode == 2
    assert "this run may not write there" in sealed.stderr
    refused = run("mount", str(own.parent / "other"))
    assert refused.returncode == 2
    assert "this run may not read" in refused.stderr
    assert len(agent.seen) == asked, "the machine is not asked for what the run may not see"


@needs_landlock
def test_a_jailed_run_without_a_screen_is_told_so(jailed):
    _own, run = jailed
    told = run("status")
    assert told.returncode == 2
    assert "no screen is open for this user" in told.stderr
    assert "`desktop-sessions`" in told.stderr
    assert "as a `util` action" in told.stderr


def test_an_action_that_was_never_taken_is_said_not_to_have_happened(monkeypatch, desktop,
                                                                     socket_path, capsys):
    """A screen too busy to take the request is open, and a refused door is no missing screen."""
    with (socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as door,
          socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as waiting):
        door.bind(socket_path)
        door.listen(0)
        waiting.connect(socket_path)
        assert desktop.main(["click", "1", "2"]) == 2
    busy = capsys.readouterr().err
    assert "the screen is busy" in busy
    assert "was not carried out" in busy

    def refuse(_connection):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(desktop._AgentConnection, "connect", refuse)
    assert desktop.main(["click", "1", "2"]) == 2
    shut = capsys.readouterr().err
    assert "cannot be reached" in shut
    assert "no screen is open" not in shut


def test_the_agents_socket_is_named_by_the_uid(monkeypatch, desktop):
    monkeypatch.delenv(desktop.SOCKET_VAR, raising=False)
    assert desktop.agent_socket() == f"/run/user/{os.getuid()}/desktop-agent.sock"


@pytest.mark.parametrize(("hangs", "said"), [(True, "got no answer within"),
                                             (False, "the screen went away during /input")])
def test_an_unanswered_action_may_have_happened(monkeypatch, desktop, socket_path, capsys, hangs,
                                                said):
    """Once a request is sent, neither silence nor a closed connection says it was not done."""
    monkeypatch.setattr(desktop, "_timeout", lambda: 0.3)
    over = threading.Event()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as door:
        door.bind(socket_path)
        door.listen()

        def swallow() -> None:
            conn, _ = door.accept()
            with conn:
                conn.recv(65536)
                if hangs:
                    over.wait(10)

        serving = threading.Thread(target=swallow, daemon=True)
        serving.start()
        assert desktop.main(["click", "1", "2"]) == 2
        over.set()
        serving.join(10)
    err = capsys.readouterr().err
    assert said in err
    assert "look at the screen before repeating it" in err


def test_every_command_is_answered_and_shown_in_the_usage_block(desktop):
    """A caller is shown the usage block alone, so a command missing there is never called."""
    commands = next(a.choices for a in desktop.parser()._actions if a.dest == "cmd")
    usage = parse_header(Path(desktop.__file__).read_text(encoding="utf-8"))["usage"]
    for name, parser in commands.items():
        assert callable(parser.get_default("run")), name
        assert f" {name}" in usage, name
