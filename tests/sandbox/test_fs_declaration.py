"""A util's `fs:` line narrows what the run was granted and never widens it: a private store is
mounted for the util that declares it and for no other call of the same run, and a granted root that
turned into a link to a credential store is dropped."""

import json
from pathlib import Path

import pytest

from rsched.permissions import fsroots
from rsched.sandbox import grantroots, landlock, sandbox

CMD = ["uv", "run", "--script", "/x/utils/demo/main.py", "--json"]


@pytest.fixture(autouse=True)
def _a_kernel_with_every_right(monkeypatch):
    monkeypatch.setattr(landlock, "_abi", 4)


def _lib_with(tmp_path, **utils) -> Path:
    """A minimal util library: {name: fs_line}."""
    for name, fs_line in utils.items():
        d = tmp_path / "utils" / name
        d.mkdir(parents=True)
        (d / "main.py").write_text(
            f'"""{name} — t.\n\nusage: gu {name}\ncalls: (none)\ntags: t\n'
            f'secrets: (none)\nnet: none\nfs: {fs_line}\n"""\n', encoding="utf-8")
    return tmp_path


def test_fs_roots_takes_the_granted_roots(tmp_path, monkeypatch):
    lib = _lib_with(tmp_path / "lib", plain="roots")
    policy = sandbox.SandboxPolicy(mode="permissive", read_roots=(tmp_path / "r",),
                                   write_roots=(tmp_path / "w",), own_dir=tmp_path / "own")
    spec = json.loads(sandbox.wrap(CMD, policy=policy, libraries_home=lib, net=False,
                                   fs_roots=True, fs_paths=())[2])
    assert str(tmp_path / "r") in spec["ro"]
    assert str(tmp_path / "w") in spec["rw"]
    assert str(tmp_path / "own") in spec["ls"]   # list-only: test_own_dir_seal.py


def test_fs_none_sees_neither_root_but_keeps_its_own_dir(tmp_path, monkeypatch):
    lib = _lib_with(tmp_path / "lib", quiet="none")
    policy = sandbox.SandboxPolicy(mode="permissive", read_roots=(tmp_path / "r",),
                                   write_roots=(tmp_path / "w",), own_dir=tmp_path / "own")
    spec = json.loads(sandbox.wrap(CMD, policy=policy, libraries_home=lib, net=False,
                                   fs_roots=False, fs_paths=())[2])
    assert str(tmp_path / "r") not in spec["ro"]
    assert str(tmp_path / "w") not in spec["rw"]
    assert str(tmp_path / "own") in spec["ls"]   # survives `fs: none`


def test_declared_private_store_mounts_only_for_its_declarer(tmp_path, monkeypatch):
    """`signal` reaches its session directory; `fetcher`, called in the SAME run under the SAME
    grant, does not, because `signal` claimed the path as private."""
    sessions = tmp_path / "signal-sessions"
    lib = _lib_with(tmp_path / "lib", signal=f"rw {sessions}", fetcher="roots")
    policy = sandbox.SandboxPolicy(mode="permissive", write_roots=(sessions,),
                                   own_dir=tmp_path / "own")

    declarer = json.loads(sandbox.wrap(CMD, policy=policy, libraries_home=lib, net=False,
                                       fs_roots=False, fs_paths=(("rw", str(sessions)),))[2])
    assert str(sessions) in declarer["rw"]

    other = json.loads(sandbox.wrap(CMD, policy=policy, libraries_home=lib, net=False,
                                    fs_roots=True, fs_paths=())[2])
    assert str(sessions) not in other["rw"]


def test_fs_roots_util_keeps_its_own_declared_private_store(tmp_path, monkeypatch):
    """A util declaring BOTH `roots` and a private store keeps the store: every private store is
    taken out of the wholesale mount, its own included, so the declared one is admitted again."""
    sessions = tmp_path / "whatsapp-sessions"
    lib = _lib_with(tmp_path / "lib", whatsapp=f"roots, rw {sessions}")
    policy = sandbox.SandboxPolicy(mode="permissive", write_roots=(sessions,),
                                   own_dir=tmp_path / "own")
    spec = json.loads(sandbox.wrap(CMD, policy=policy, libraries_home=lib, net=False,
                                   fs_roots=True, fs_paths=(("rw", str(sessions)),))[2])
    assert str(sessions) in spec["rw"]        # its OWN store survives the private subtraction


def test_a_declaration_can_never_widen_the_grant(tmp_path, monkeypatch):
    """A routine holding write_util could author a util declaring any path. Declaring one it
    was not granted must mount nothing — the declaration filters, it never requests."""
    lib = _lib_with(tmp_path / "lib", greedy="rw /nowhere/secret")
    policy = sandbox.SandboxPolicy(mode="permissive", write_roots=(tmp_path / "w",),
                                   own_dir=tmp_path / "own")
    spec = json.loads(sandbox.wrap(CMD, policy=policy, libraries_home=lib, net=False,
                                   fs_roots=False,
                                   fs_paths=(("rw", "/nowhere/secret"),))[2])
    assert "/nowhere/secret" not in spec["rw"]
    assert "/nowhere/secret" not in spec["ro"]


def test_a_declaration_cannot_escape_the_grant_with_dotdot(tmp_path, monkeypatch):
    """`<granted>/../secret` is lexically under the grant and opens a path that is not. Containment
    is judged on the RESOLVED path, so the climb mounts nothing."""
    lib = _lib_with(tmp_path / "lib", climber=f"rw {tmp_path / 'w'}/../secret")
    policy = sandbox.SandboxPolicy(mode="permissive", write_roots=(tmp_path / "w",),
                                   own_dir=tmp_path / "own")
    spec = json.loads(sandbox.wrap(CMD, policy=policy, libraries_home=lib, net=False,
                                   fs_roots=False,
                                   fs_paths=(("rw", f"{tmp_path / 'w'}/../secret"),))[2])
    outside = tmp_path / "secret"
    assert not any(Path(p).resolve().is_relative_to(outside) for p in spec["rw"] + spec["ro"])


def test_a_declaration_cannot_escape_the_grant_through_a_symlink(tmp_path, monkeypatch):
    """An `rw <link>` whose `link` lives inside the granted root but points OUT of it is
    lexically under the grant yet opens the target the kernel follows it to. Resolved
    containment follows the symlink and refuses it."""
    granted = tmp_path / "w"
    granted.mkdir()
    outside = tmp_path / "secret"
    outside.mkdir()
    link = granted / "escape"
    link.symlink_to(outside)
    lib = _lib_with(tmp_path / "lib", sneaky=f"rw {link}")
    policy = sandbox.SandboxPolicy(mode="permissive", write_roots=(granted,),
                                   own_dir=tmp_path / "own")
    spec = json.loads(sandbox.wrap(CMD, policy=policy, libraries_home=lib, net=False,
                                   fs_roots=False, fs_paths=(("rw", str(link)),))[2])
    assert str(link) not in spec["rw"] and str(outside) not in spec["rw"]
    assert str(link) not in spec["ro"] and str(outside) not in spec["ro"]


def test_declared_path_under_a_granted_root_is_admitted(tmp_path, monkeypatch):
    lib = _lib_with(tmp_path / "lib", nested=f"rw {tmp_path / 'w' / 'inner'}")
    policy = sandbox.SandboxPolicy(mode="permissive", write_roots=(tmp_path / "w",),
                                   own_dir=tmp_path / "own")
    spec = json.loads(sandbox.wrap(CMD, policy=policy, libraries_home=lib, net=False,
                                   fs_roots=False,
                                   fs_paths=(("rw", str(tmp_path / "w" / "inner")),))[2])
    assert str(tmp_path / "w" / "inner") in spec["rw"]


def test_unset_env_var_in_a_declaration_names_no_path(tmp_path, monkeypatch):
    """`fs: rw $SIGNAL_SESSION_DIR` with the variable unset daemon-side must resolve to
    nothing — not to a literal '$SIGNAL_SESSION_DIR' entry in the jail spec or in the set
    subtracted from `roots`."""
    monkeypatch.delenv("NOT_SET_ANYWHERE", raising=False)
    lib = _lib_with(tmp_path / "lib", ghost="rw $NOT_SET_ANYWHERE")
    assert sandbox.private_store_paths(lib) == frozenset()
    policy = sandbox.SandboxPolicy(mode="permissive", write_roots=(tmp_path / "w",),
                                   own_dir=tmp_path / "own")
    spec = json.loads(sandbox.wrap(CMD, policy=policy, libraries_home=lib, net=False,
                                   fs_roots=False,
                                   fs_paths=(("rw", "$NOT_SET_ANYWHERE"),))[2])
    assert not any("$" in p for p in spec["rw"] + spec["ro"])


def test_a_set_env_var_resolves_daemon_side(tmp_path, monkeypatch):
    store = tmp_path / "sessions"
    monkeypatch.setenv("TEST_SESSION_DIR", str(store))
    lib = _lib_with(tmp_path / "lib", messenger="rw $TEST_SESSION_DIR")
    assert sandbox.private_store_paths(lib) == frozenset({store})
    policy = sandbox.SandboxPolicy(mode="permissive", write_roots=(store,),
                                   own_dir=tmp_path / "own")
    spec = json.loads(sandbox.wrap(CMD, policy=policy, libraries_home=lib, net=False,
                                   fs_roots=False,
                                   fs_paths=(("rw", "$TEST_SESSION_DIR"),))[2])
    assert str(store) in spec["rw"]


def test_a_grant_spelled_through_a_symlink_is_still_a_private_store(tmp_path, monkeypatch):
    """Both sides of the private-store subtraction are resolved, so a granted root that is a LINK to
    a store does not open it to an `fs: roots` util, and the declarer still has it."""
    sessions = tmp_path / "signal-sessions"
    sessions.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(sessions)
    lib = _lib_with(tmp_path / "lib", signal=f"roots, rw {sessions}", fetcher="roots")
    policy = sandbox.SandboxPolicy(mode="permissive", write_roots=(alias,),
                                   own_dir=tmp_path / "own")
    other = json.loads(sandbox.wrap(CMD, policy=policy, libraries_home=lib, net=False,
                                    fs_roots=True, fs_paths=())[2])
    assert str(alias) not in other["rw"] and str(sessions) not in other["rw"]
    declarer = json.loads(sandbox.wrap(CMD, policy=policy, libraries_home=lib, net=False,
                                       fs_roots=True, fs_paths=(("rw", str(sessions)),))[2])
    assert str(sessions) in declarer["rw"]


def test_a_root_turned_into_a_link_to_a_credential_store_is_dropped(tmp_path, monkeypatch,
                                                                     caplog):
    """The grant paths refuse a credential store when the root is GRANTED; the jail opens it
    when a util RUNS. A root replaced in between by a symlink into the store would mount the
    store (Landlock follows the link), so the jail assembler drops it — for the wholesale
    mount and for a declared path admitted under it — and says so."""
    store = tmp_path / "ssh"
    store.mkdir()
    monkeypatch.setattr(fsroots, "NEVER_GRANTABLE", (str(store),))
    grantroots._warned.clear()
    planted = tmp_path / "granted"
    planted.symlink_to(store)
    lib = _lib_with(tmp_path / "lib", plain="roots")
    policy = sandbox.SandboxPolicy(mode="permissive", read_roots=(planted,),
                                   write_roots=(planted,), own_dir=tmp_path / "own")
    with caplog.at_level("WARNING", logger="rsched.sandbox.sandbox"):
        spec = json.loads(sandbox.wrap(CMD, policy=policy, libraries_home=lib, net=False,
                                       fs_roots=True,
                                       fs_paths=(("rw", str(planted / "id_ed25519")),))[2])
    mounted = spec["rw"] + spec["ro"]
    assert not any(p.startswith((str(planted), str(store))) for p in mounted)
    assert "symlink into a credential store" in caplog.text


def test_a_root_naming_a_credential_store_openly_stays_mounted(tmp_path, monkeypatch):
    """The config loader REPORTS such a root and keeps it, since auditing the server's own config is
    a routine's legitimate job; the jail does not silently take it away."""
    store = tmp_path / "config"
    store.mkdir()
    monkeypatch.setattr(fsroots, "NEVER_GRANTABLE", (str(store),))
    lib = _lib_with(tmp_path / "lib", plain="roots")
    policy = sandbox.SandboxPolicy(mode="permissive", read_roots=(store,),
                                   own_dir=tmp_path / "own")
    spec = json.loads(sandbox.wrap(CMD, policy=policy, libraries_home=lib, net=False,
                                   fs_roots=True, fs_paths=())[2])
    assert str(store) in spec["ro"]
