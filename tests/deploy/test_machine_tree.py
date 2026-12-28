"""The folders a user of the virtual machine sees (deploy/machine/broker): the union of what its
leases name, the steps between two such trees, and the real mounts the root helper makes of them."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import textwrap
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "deploy"))

from machine.broker import helper as helper_module
from machine.broker import tree
from machine.broker.config import Environment
from machine.broker.helper import Helper, HelperServer
from machine.broker.stage import Judge, open_real
from machine.broker.tree import Entry
from machine.broker.wire import RefusalError

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"


def _tree(**modes: str) -> dict[str, Entry]:
    """`a_b="ro"` is the entry /a/b, read-only."""
    entries = ("/" + name.replace("_", "/") for name in modes)
    return {path: Entry(path, mode) for path, mode in zip(entries, modes.values(), strict=True)}


def _modes(entries: dict[str, Entry]) -> dict[str, str]:
    return {path: entry.mode for path, entry in entries.items()}


def test_a_union_takes_nothing_from_any_lease():
    one = _tree(a="list", a_s="rw", a_y="ro", r="ro")
    two = _tree(r="rw", r_sub="ro", a="ro")
    assert _modes(tree.union([one.values()])) == _modes(one)
    assert _modes(tree.union([one.values(), two.values()])) == {
        "/a": "ro", "/a/s": "rw", "/r": "rw", "/r/sub": "ro"}, "no lease may write /r/sub"


def test_a_sealed_child_of_a_writable_folder_stays_sealed():
    assert _modes(tree.union([_tree(w="rw", w_seal="ro").values()])) == {"/w": "rw",
                                                                         "/w/seal": "ro"}


def test_an_unchanged_entry_is_mounted_again_when_the_folder_above_it_changes():
    """Mounting the folder above would cover it, and unmounting that one would carry it off."""
    old, new = _tree(a_b="rw"), _tree(a="ro", a_b="rw")
    gone, added = tree.changes(old, new)
    assert gone == ["/a/b"] and [e.path for e in added] == ["/a", "/a/b"]
    gone, added = tree.changes(new, old)
    assert gone == ["/a/b", "/a"] and [e.path for e in added] == ["/a/b"]


def test_a_directory_of_the_skeleton_moves_nothing_beneath_it():
    gone, added = tree.changes(_tree(a_b="rw"), _tree(a="list", a_b="rw"))
    assert gone == [] and [e.path for e in added] == ["/a"]


def test_the_guest_binds_the_topmost_entries_only():
    assert tree.tops(_tree(a="list", a_b="rw", ab="ro", c_d="ro")) == ["/a", "/ab", "/c/d"]


@pytest.mark.parametrize("raw", [
    {}, ["/a"], [{"path": "a", "mode": "ro"}], [{"path": "/", "mode": "ro"}],
    [{"path": "/a/", "mode": "ro"}], [{"path": "/a/../b", "mode": "ro"}],
    [{"path": "/a", "mode": "hidden"}], [{"path": "/a", "mode": "ro", "why": ""}],
    [{"path": "/a", "mode": "ro"}, {"path": "/a", "mode": "rw"}]])
def test_a_tree_that_is_none_is_refused(raw):
    with pytest.raises(RefusalError):
        tree.parse(raw)


# ---- what may be staged at all ----------------------------------------------------------------


def test_the_helper_never_makes_a_routines_settings_writable(tmp_path):
    home = tmp_path / "routines"
    (home / "foo" / "state").mkdir(parents=True)
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "routine.yaml").write_text("")
    engine = tmp_path / "engine"
    judge = Judge([tmp_path], [home], [engine])
    judge.check(Entry(str(home / "foo" / "state"), "rw"))
    judge.check(Entry(str(home / "foo"), "list"))
    judge.check(Entry(str(home / "foo" / "routine.yaml"), "ro"))
    for path in (home / "foo" / "routine.yaml", home / "foo", home / "new", home, tmp_path,
                 tmp_path / "work", engine / "loop.py"):
        with pytest.raises(RefusalError, match="writable"):
            judge.check(Entry(str(path), "rw"))
    with pytest.raises(RefusalError, match="reach"):
        judge.check(Entry("/etc", "ro"))


def test_the_helper_never_stages_the_brokers_own_files(tmp_path):
    control = tmp_path / "vm" / "machine"
    judge = Judge([tmp_path], [], [], [control])
    judge.check(Entry(str(tmp_path / "vm"), "list"))
    for path, mode in ((control, "list"), (control / "key", "ro"), (tmp_path / "vm", "ro")):
        with pytest.raises(RefusalError, match="machine's own"):
            judge.check(Entry(str(path), mode))


def test_a_path_through_a_symbolic_link_is_not_opened(tmp_path):
    """The file daemon is under no jail: a link put in a folder's place would show the guest what
    the run may not see."""
    real = tmp_path.resolve()
    (real / "secret").mkdir()
    (real / "link").symlink_to(real / "secret")
    (real / "secret" / "inner").mkdir()
    for path in ("link", "link/inner"):
        with pytest.raises(RefusalError, match="symbolic link"):
            open_real(str(real / path))
    os.close(open_real(str(real / "secret" / "inner")))


# ---- real mounts ------------------------------------------------------------------------------

#: Runs in a user and mount namespace of its own, where this test is root over nothing but itself.
_STAGING = textwrap.dedent("""
    import json, os, sys
    from pathlib import Path
    sys.path.insert(0, sys.argv[1])
    from machine.broker.stage import Judge, Stage
    from machine.broker.tree import Entry
    from machine.broker.wire import RefusalError

    base = Path(sys.argv[2])
    home, own = base / "h", base / "h/routines/a"
    for folder in ("state", ".memory"):
        (own / folder).mkdir(parents=True)
    (base / "h/big/sub").mkdir(parents=True)
    (base / "h/big/sub/hidden").write_text("")
    for name in ("routine.yaml", "LEDGER.md"):
        (own / name).write_text("old")
    stage = Stage(base / "stage", Judge([home], [home / "routines"]))
    seen = base / "stage" / str(own)[1:]
    out = {}

    def tried(path):
        try:
            path.write_text("guest")
        except OSError as exc:
            return exc.strerror
        return "written"

    def entry(path, mode, optional=False):
        return Entry(str(path), mode, optional)

    out["skipped"] = stage.bind([
        entry(own, "list"), entry(own / "state", "rw"), entry(own / "routine.yaml", "ro"),
        entry(own / "LEDGER.md", "rw"), entry(own / "gone", "rw", True),
        entry(home / "big", "rw"), entry(home / "big/sub", "list")])
    out["names"] = sorted(os.listdir(seen))
    out["seal"] = tried(seen / "routine.yaml")
    out["ledger"] = tried(seen / "LEDGER.md")
    out["state"] = tried(seen / "state/f")
    out["masked"] = os.listdir(base / "stage" / str(home)[1:] / "big/sub")
    try:
        stage.bind([entry(home / "big2", "ro")])
    except RefusalError as exc:
        out["missing"] = exc.message
    (home / "later").mkdir()
    try:
        stage.bind([entry(home / "later", "ro"), entry(home / "nowhere", "ro")])
    except RefusalError:
        out["together"] = (base / "stage" / str(home)[1:] / "later").exists()
    stage.unbind([str(home / "big/sub"), str(own / "state"), str(home / "big")])
    out["left"] = sorted(os.listdir(seen))
    out["host"] = [sorted(os.listdir(own)), os.listdir(home / "big/sub"),
                   (own / "LEDGER.md").read_text(), (own / "state/f").read_text()]
    stage.close()
    out["closed"] = (base / "stage").exists()
    print(json.dumps(out))
""")


def test_a_staged_tree_shows_the_named_entries_and_holds_its_seals(tmp_path):
    """With the mount calls the helper makes. Root in the stage is what the guest's root is at most:
    it can write neither the sealed file nor see the withheld folder."""
    probe = subprocess.run(["unshare", "-Urm", "true"], capture_output=True, check=False)
    if probe.returncode:
        pytest.skip("this kernel gives an unprivileged user no namespace to mount in")
    done = subprocess.run(["unshare", "-Urm", sys.executable, "-c", _STAGING, str(DEPLOY),
                           str(tmp_path.resolve())], capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout)
    assert out["names"] == ["LEDGER.md", "routine.yaml", "state"], "no .memory, and no trace of it"
    assert [Path(p).name for p in out["skipped"]] == ["gone"]
    assert out["seal"] == "Read-only file system"
    assert (out["ledger"], out["state"], out["masked"]) == ("written", "written", [])
    assert "big2" in out["missing"]
    assert out["together"] is False, "a refused request leaves nothing behind"
    assert out["left"] == ["LEDGER.md", "routine.yaml"]
    assert out["host"] == [[".memory", "LEDGER.md", "routine.yaml", "state"], ["hidden"],
                           "guest", "guest"]
    assert out["closed"] is False


#: The same, with somebody outside the namespace replacing what was mounted on.
_REPLACED = textwrap.dedent("""
    import json, os, sys
    from pathlib import Path
    sys.path.insert(0, sys.argv[1])
    from machine.broker.stage import Judge, Stage
    from machine.broker.tree import Entry

    base = Path(sys.argv[2])
    big = base / "h/big"
    seen = base / "stage" / str(big)[1:]
    stage = Stage(base / "stage", Judge([base / "h"], [base / "h/routines"]))
    entries = [Entry(str(big / n), m) for n, m in
               (("file", "rw"), ("gone", "rw"), ("masked", "list"))]
    stage.bind([Entry(str(big), "ro"), *entries])
    before = os.listdir(seen / "masked")
    print("bound", flush=True)
    sys.stdin.readline()
    stage.unbind([e.path for e in entries])
    stage.bind([entries[0], entries[2]])
    (seen / "file").write_text("guest")
    print(json.dumps([before, os.listdir(seen / "masked"), sorted(os.listdir(seen))]))
    stage.close()
""")


def test_what_the_host_replaced_beneath_a_whole_folder_is_staged_anew(tmp_path):
    """The kernel drops a mount whose place is deleted or renamed over from elsewhere. Taking it away
    is then no error, or the user could not get another command."""
    if subprocess.run(["unshare", "-Urm", "true"], capture_output=True, check=False).returncode:
        pytest.skip("this kernel gives an unprivileged user no namespace to mount in")
    base = tmp_path.resolve()
    big = base / "h" / "big"
    for folder in ("gone", "masked"):
        (big / folder).mkdir(parents=True)
    (big / "file").write_text("old")
    with subprocess.Popen(["unshare", "-Urm", sys.executable, "-c", _REPLACED, str(DEPLOY),
                           str(base)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True) as child:
        assert child.stdout is not None
        assert child.stdout.readline() == "bound\n"
        (big / "fresh").write_text("new")
        (big / "fresh").replace(big / "file")
        for folder in ("gone", "masked"):
            (big / folder).rmdir()
        (big / "masked").mkdir()
        (big / "masked" / "secret").write_text("")
        out, _ = child.communicate("\n", timeout=30)
    assert child.returncode == 0
    assert json.loads(out) == [[], [], ["file", "masked"]]
    assert (big / "file").read_text() == "guest"


# ---- the helper's door --------------------------------------------------------------------------


@pytest.fixture
def helper(tmp_path, monkeypatch):
    """A root helper on a real socket, its caller being this process; yields it and its rules."""
    monkeypatch.chdir(tmp_path)         # a socket's name is short from here
    env = Environment(home=tmp_path, control=tmp_path, state=tmp_path, share_roots=(tmp_path,),
                      checkout=tmp_path, runtime=Path())
    rules: list[tuple[str, list[str]]] = []

    def apply(mode, addresses):
        if mode == "allow":
            raise ValueError("192.0.2.300 is no address")
        rules.append((mode, addresses))

    class Names:
        """The forwarders as the helper sees them."""

        def __init__(self) -> None:
            self.told: list[tuple[str, list[str]]] = []
            self.refused = [{"from": "192.0.2.2", "to": "a.example", "port": "", "at": 1.0}]

        def follow(self, mode, names) -> None:
            self.told.append((mode, names))

        def take_refused(self) -> list[dict]:
            return self.refused

    def blocked():
        if server.broken:
            raise OSError("ipset save: no such set")
        yield {"from": "192.0.2.3", "to": "203.0.113.9", "port": "tcp 443", "at": 2.0}

    server = HelperServer(env, os.getuid(), Names(), apply, blocked)
    server.broken = False
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    yield server, rules
    server.shutdown()
    server.server_close()


def test_the_helper_carries_out_a_rule_and_names_what_it_refuses(helper):
    server, rules = helper
    broker = Helper(server.env.runtime)
    broker.firewall("block", ["192.0.2.7"], ["a.example"])
    assert rules == [("block", ["192.0.2.7"])] and server.forwarders.told == [("block", ["a.example"])]
    with pytest.raises(RefusalError, match="no address"):
        broker.firewall("allow", ["192.0.2.300"], [])
    with pytest.raises(RefusalError, match="no host name"):
        broker.firewall("block", [], ["a/192.0.2.1"])
    with pytest.raises(RefusalError, match="reach"):
        broker.bind(20000, [Entry("/etc/shadow", "ro")])
    broker.unstage(20000)
    broker.unstage(20001)


def test_the_helper_tells_what_was_blocked_by_address_and_by_name(helper):
    server, _ = helper
    broker = Helper(server.env.runtime)
    assert [(row["from"], row["to"], row["port"]) for row in broker.blocked()] == [
        ("192.0.2.3", "203.0.113.9", "tcp 443"), ("192.0.2.2", "a.example", "")]
    server.broken = True
    with pytest.raises(RefusalError, match="no such set"):
        broker.blocked()


def test_the_helper_answers_no_other_user(helper):
    server, rules = helper
    server.caller_uid = os.getuid() + 1
    with pytest.raises(RefusalError, match="broker alone"):
        Helper(server.env.runtime).firewall("block", [], [])
    assert rules == []


def test_the_broker_waits_for_a_helper_that_is_still_starting(helper):
    """An earlier container's socket file lies there already, and nobody listens behind it."""
    server, rules = helper
    runtime, sock = server.env.runtime, server.env.runtime / "helper.sock"
    sock.rename(runtime / "later")
    with socket.socket(socket.AF_UNIX) as stale:
        stale.bind(str(sock))
    starts = threading.Timer(0.3, lambda: (runtime / "later").replace(sock))
    starts.start()
    try:
        Helper(runtime).firewall("block", [], [])
    finally:
        starts.join()
    assert len(rules) == 1


def test_a_helper_that_is_not_there_is_a_refusal(tmp_path, monkeypatch):
    monkeypatch.setattr(helper_module, "START_S", 0.2)
    with pytest.raises(RefusalError, match="does not answer"):
        Helper(tmp_path).firewall("block", [], [])
