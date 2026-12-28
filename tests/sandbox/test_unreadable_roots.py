"""A granted root the kernel cannot read, as a flaky mount answering EIO: a read root is dropped and
named, a write root refuses the call by name, and composing the jail never raises."""

import errno
import json
import os
from pathlib import Path

import pytest

from rsched.sandbox import grantroots, landlock, sandbox

CMD = ["uv", "run", "--script", "/x/utils/demo/main.py", "--json"]


@pytest.fixture(autouse=True)
def _a_kernel_with_every_right_and_nothing_warned_yet(monkeypatch):
    monkeypatch.setattr(landlock, "_abi", 4)
    monkeypatch.setattr(grantroots, "_warned", set())


def _make_unreadable(monkeypatch, victim: Path) -> None:
    """Present `victim` the way a flaky mount does: every kernel probe of it raises EIO."""
    real_stat, real_mkdir, real_resolve = os.stat, Path.mkdir, Path.resolve
    vic = str(victim)

    def _is_victim(p) -> bool:
        return str(p).startswith(vic)

    def fake_stat(path, *a, **kw):
        if _is_victim(path):
            raise OSError(errno.EIO, "Input/output error", str(path))
        return real_stat(path, *a, **kw)

    def fake_mkdir(self, *a, **kw):
        if _is_victim(self):
            raise OSError(errno.EIO, "Input/output error", str(self))
        return real_mkdir(self, *a, **kw)

    def fake_resolve(self, *a, **kw):
        if _is_victim(self):
            raise OSError(errno.EIO, "Input/output error", str(self))
        return real_resolve(self, *a, **kw)

    monkeypatch.setattr(os, "stat", fake_stat)
    monkeypatch.setattr(Path, "mkdir", fake_mkdir)
    monkeypatch.setattr(Path, "resolve", fake_resolve)


def test_an_unreadable_read_root_is_dropped_from_the_jail_and_named(tmp_path, monkeypatch,
                                                                   caplog):
    """The healthy grants stay; the dead one costs its own paths and a warning naming it, never the
    launch of every util in the run."""
    good = tmp_path / "data"
    good.mkdir()
    dead = tmp_path / "mnt" / "flaky"
    _make_unreadable(monkeypatch, dead)
    policy = sandbox.SandboxPolicy(mode="permissive", read_roots=(good, dead))
    with caplog.at_level("WARNING", logger="rsched.sandbox.sandbox"):
        spec = json.loads(sandbox.wrap(CMD, policy=policy, libraries_home=tmp_path, net=False,
                                       fs_roots=True, fs_paths=())[2])
    assert str(good) in spec["ro"]                   # the healthy grant is untouched
    assert str(dead) not in spec["ro"]               # the dead one is dropped, not fatal
    assert str(dead) in caplog.text and "dropped" in caplog.text
    assert "cannot be read" in caplog.text


def test_an_unreadable_read_root_does_not_break_a_util_that_never_touches_it(tmp_path,
                                                                            monkeypatch):
    """A util that opens nothing under the dead root runs as if it were not granted, and keeps its
    own directory."""
    dead = tmp_path / "mnt" / "flaky"
    _make_unreadable(monkeypatch, dead)
    policy = sandbox.SandboxPolicy(mode="permissive", read_roots=(dead,),
                                   own_dir=tmp_path / "own")
    cmd = sandbox.wrap(CMD, policy=policy, libraries_home=tmp_path, net=False,
                       fs_roots=True, fs_paths=())
    assert cmd[-len(CMD):] == CMD                    # the util still runs
    spec = json.loads(cmd[2])
    assert str(tmp_path / "own") in spec["ls"]       # and keeps its own dir


def test_an_unreadable_write_root_refuses_the_call_naming_that_root(tmp_path, monkeypatch):
    """A vanished READ root costs a read the run can discover it lost; a vanished WRITE root would
    put a write where nobody meant it, so the call is refused, naming that root."""
    dead = tmp_path / "mnt" / "flaky"
    _make_unreadable(monkeypatch, dead)
    policy = sandbox.SandboxPolicy(mode="permissive", write_roots=(dead,))
    with pytest.raises(sandbox.SandboxRefusal) as excinfo:
        sandbox.wrap(CMD, policy=policy, libraries_home=tmp_path, net=False,
                     fs_roots=True, fs_paths=())
    assert str(dead) in str(excinfo.value)
    assert "write" in str(excinfo.value)


def test_an_unreadable_root_is_not_mistaken_for_a_planted_credential_link(tmp_path,
                                                                         monkeypatch, caplog):
    """The planted-link guard runs FIRST on every root (`_without_planted_links`). An EIO root
    must be reported as unreadable — not as a symlink into a credential store, and not as an
    OSError out of the guard."""
    dead = tmp_path / "mnt" / "flaky"
    _make_unreadable(monkeypatch, dead)
    policy = sandbox.SandboxPolicy(mode="permissive", read_roots=(dead,))
    with caplog.at_level("WARNING", logger="rsched.sandbox.sandbox"):
        sandbox.wrap(CMD, policy=policy, libraries_home=tmp_path, net=False,
                     fs_roots=True, fs_paths=())
    assert "credential store" not in caplog.text


def test_every_granted_root_probe_in_wrap_goes_through_one_decision(tmp_path, monkeypatch):
    """Every granted root is judged by the ONE probe, `_unreadable`: a second place that touches a
    root on its own can raise and abort the composition."""
    asked: list[str] = []
    real = grantroots._unreadable

    def probe(root):
        asked.append(str(root))
        return real(root)

    monkeypatch.setattr(grantroots, "_unreadable", probe)
    rd, wr = tmp_path / "rd", tmp_path / "wr"
    rd.mkdir()
    policy = sandbox.SandboxPolicy(mode="permissive", read_roots=(rd,), write_roots=(wr,),
                                   own_dir=tmp_path / "own")
    sandbox.wrap(CMD, policy=policy, libraries_home=tmp_path, net=False,
                 fs_roots=True, fs_paths=())
    assert str(rd) in asked and str(wr) in asked
