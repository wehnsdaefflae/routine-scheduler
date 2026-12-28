"""What the broker of the virtual machine (deploy/machine/broker) does to its container and asks of
it: the programs it starts and with which words, the confinement it insists on, its configuration."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "deploy"))

from machine.broker import __main__ as entry
from machine.broker import confinement, filedaemon, lifecycle
from machine.broker.config import ConfigError, Environment, read_settings
from machine.broker.engineenv import EngineEnv
from machine.broker.hypervisor import Hypervisor, HypervisorError, kernel_words
from machine.broker.server import _SHAPES, ensure_key
from machine.broker.users import User, Users
from machine.broker.wire import RefusalError

import machine_builders

MACHINE = Path(__file__).resolve().parents[2] / "deploy" / "machine"

#: `ch-remote` as the broker uses it: it writes down its words and answers `info`.
_REMOTE = """#!/bin/sh
shift 2
echo "ch-remote $*" >> "$LOG"
[ "$1" = "$FAILS" ] && { echo "device busy" >&2; exit 1; }
[ "$1" = info ] && cat "$INFO"
exit 0
"""
#: `cloud-hypervisor`: it opens its API socket's name and stays.
_VMM = """#!/bin/sh
echo "cloud-hypervisor $*" >> "$LOG"
touch "${2#path=}"
exec sleep 60
"""


@pytest.fixture
def env(tmp_path):
    (tmp_path / "image").mkdir()
    return Environment(home=tmp_path, control=tmp_path / "c", state=tmp_path / "s",
                       share_roots=(tmp_path,), checkout=tmp_path, image=tmp_path / "image", tz="UTC")


@pytest.fixture
def programs(env, tmp_path, monkeypatch):
    """The hypervisor's programs replaced by scripts; yields the hypervisor and what was run."""
    tools = tmp_path / "bin"
    tools.mkdir()
    for name, text in (("ch-remote", _REMOTE), ("cloud-hypervisor", _VMM),
                       ("qemu-img", '#!/bin/sh\necho "qemu-img $*" >> "$LOG"\n')):
        (tools / name).write_text(text)
        (tools / name).chmod(0o755)
    log, info = tmp_path / "log", tmp_path / "info"
    log.touch()
    info.write_text(json.dumps({"device_tree": {}}))
    monkeypatch.setenv("PATH", f"{tools}:/usr/bin:/bin")
    monkeypatch.setenv("LOG", str(log))
    monkeypatch.setenv("INFO", str(info))
    monkeypatch.setenv("FAILS", "")
    hypervisor = Hypervisor(env)
    yield hypervisor, lambda: log.read_text().splitlines()
    hypervisor.kill()


def _started(ran) -> str:
    """The hypervisor's command line, once its process has written it."""
    machine_builders.until(lambda: any(r.startswith("cloud-hypervisor") for r in ran()))
    return next(r for r in reversed(ran()) if r.startswith("cloud-hypervisor"))


def _can_set_own_rank() -> bool:
    """May this process set the out-of-memory rank of a child of its own? A sandbox that does
    not grant `/proc` refuses it, and then the rank says nothing about the code under test.
    """
    probe = subprocess.Popen(["sleep", "5"])
    try:
        Path(f"/proc/{probe.pid}/oom_score_adj").write_text("500\n", encoding="ascii")
        return True
    except OSError:
        return False
    finally:
        probe.kill()
        probe.wait()


def test_a_clean_boot_starts_the_image_with_both_links_and_a_vsock(programs, env):
    hypervisor, ran = programs
    hypervisor.boot(4096)
    words = _started(ran)
    assert ran()[0].startswith("qemu-img create") and "root.img" in ran()[0]
    for part in ("size=4096M,shared=on", "tap=mchcmd,mac=52:54:00:d5:01:01",
                 "tap=mchscr,mac=52:54:00:d5:01:02", f"cid=3,socket={env.state}/run/vsock.sock",
                 "init_on_free=1"):
        assert part in words, part
    assert hypervisor.proc is not None
    rank = Path(f"/proc/{hypervisor.proc.pid}/oom_score_adj").read_text().strip()
    if rank != "500" and not _can_set_own_rank():
        pytest.skip("this host refuses /proc/<pid>/oom_score_adj even for one's own child, so "
                    "the rank cannot be set here — the boot itself is what is asserted above")
    assert rank == "500", "the kernel takes a run before the machine, the machine before the daemon"
    hypervisor.kill()
    assert not hypervisor.alive()


def test_the_kernel_command_line_carries_what_the_guest_needs():
    assert kernel_words("Europe/Berlin").split()[-3:] == [
        "rsched.commands=192.168.249.1/25", "rsched.screens=192.168.249.129/25", "rsched.tz=Europe/Berlin"]


def test_a_save_pauses_writes_and_ends_and_a_restore_lets_it_run_on(programs, tmp_path):
    hypervisor, ran = programs
    hypervisor.boot(2048)
    _started(ran)
    hypervisor.save(tmp_path / "snap")
    assert ran()[-2:] == ["ch-remote pause", f"ch-remote snapshot file://{tmp_path}/snap"]
    assert not hypervisor.alive()
    hypervisor.restore(tmp_path / "snap")
    assert ran()[-2:] == [
        (f"cloud-hypervisor --api-socket path={hypervisor.sockets}/api.sock "
         f"--restore source_url=file://{tmp_path}/snap"), "ch-remote resume"]


def test_a_device_is_gone_only_when_the_guest_let_go_of_it(programs, tmp_path, monkeypatch):
    """The file daemon behind it is stopped next, which would hang a guest that still had it."""
    hypervisor, ran = programs
    hypervisor.attach_folder("tree-20000", tmp_path / "t.sock")
    hypervisor.attach_disk("home-20000", tmp_path / "h.img")
    assert ran() == [
        f"ch-remote add-fs tag=tree-20000,socket={tmp_path}/t.sock,id=tree-20000",
        f"ch-remote add-disk path={tmp_path}/h.img,image_type=raw,id=home-20000,serial=home-20000"]
    hypervisor.detach("tree-20000")
    monkeypatch.setattr("machine.broker.hypervisor._DETACH_WAIT_S", 0.1)
    (tmp_path / "info").write_text(json.dumps({"device_tree": {"tree-20000": {}}}))
    with pytest.raises(HypervisorError, match="tree-20000"):
        hypervisor.detach("tree-20000")
    (tmp_path / "info").write_text("{}")
    with pytest.raises(HypervisorError, match="cannot be read"):
        hypervisor.detach("tree-20000")


def test_a_command_the_hypervisor_refuses_carries_its_words(programs, monkeypatch, tmp_path):
    hypervisor, _ = programs
    monkeypatch.setenv("FAILS", "add-fs")
    with pytest.raises(HypervisorError, match="add-fs failed: device busy"):
        hypervisor.attach_folder("tree-1", tmp_path / "t.sock")


def test_the_file_daemon_shows_the_operators_files_as_the_users(tmp_path):
    words = filedaemon.arguments(tmp_path / "stage", tmp_path / "s", 20003, (1000, 1001))
    assert words[words.index("--translate-uid") + 1] == "map:20003:1000:1"
    assert words[words.index("--translate-gid") + 1] == "map:20003:1001:1"
    assert "--announce-submounts" in words


def test_a_file_daemon_that_does_not_come_up_is_a_refusal(tmp_path, monkeypatch):
    monkeypatch.setattr(filedaemon, "PROGRAM", "false")
    with pytest.raises(RefusalError, match="did not start"):
        filedaemon.FileDaemon(tmp_path, tmp_path / "s", tmp_path / "log", 20000)


def test_a_home_disk_has_its_name_only_once_it_holds_a_filesystem(env, monkeypatch):
    """It is kept for good, so a half-made one would be attached ever after and never mount."""
    users, user = Users(env, lambda: 0.0), User("routines", "alpha")

    def fails(argv, **_kwargs):
        raise subprocess.CalledProcessError(1, argv)

    monkeypatch.setattr("machine.broker.users.subprocess.run", fails)
    with pytest.raises(RefusalError, match="home disk"):
        users.home_disk(user, 20000)
    assert list((env.state / "homes").iterdir()) == []
    made: list[list[str]] = []
    monkeypatch.setattr("machine.broker.users.subprocess.run", lambda argv, **_k: made.append(argv))
    disk = users.home_disk(user, 20000)
    assert disk.name == "routines--alpha.img" and "root_owner=20000:20000" in made[0]
    assert users.home_disk(user, 20000) == disk and len(made) == 1


def test_a_sync_that_fails_leaves_no_copy_that_looks_right(env, tmp_path):
    (tmp_path / "uv.lock").write_text("lock")
    (tmp_path / "pyproject.toml").write_text("")
    venv = tmp_path / "venv"
    venv.mkdir()
    results = iter([OSError("no space left"), None])

    def sync(_checkout, _venv):
        if failure := next(results):
            raise failure

    copy = EngineEnv(tmp_path, venv, sync)
    with pytest.raises(RefusalError, match="no space left"):
        copy.refresh(lambda: False)
    copy.refresh(lambda: False)
    copy.refresh(lambda: True)


# ---- configuration ------------------------------------------------------------------------------


def test_the_environment_is_complete_or_the_broker_does_not_start():
    good = {"HOME": "/home/operator", "MACHINE_SHARE_ROOTS": "/home/operator/routines:/srv",
            "MACHINE_CHECKOUT": "/srv/checkout"}
    env = Environment.read(good)
    assert env.control == Path("/home/operator/.local/share/rsched-vm/machine")
    assert env.share_roots == (Path("/home/operator/routines"), Path("/srv"))
    assert (env.cpus, env.home_gb) == (2, 16)
    for wrong in ({"MACHINE_SHARE_ROOTS": ""}, {"MACHINE_CPUS": "many"}, {"MACHINE_HOME_GB": "0"}):
        with pytest.raises(ConfigError, match=next(iter(wrong))):
            Environment.read({**good, **wrong})


def _settings(tmp_path, **changes) -> Path:
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({
        "version": 1, "memory_mb": 4096, "idle_suspend_min": 5, "max_screens": 3,
        "fresh_boot_h": 24, "network": {"mode": "block", "entries": []}, **changes}))
    return path


def test_settings_are_read_whole(tmp_path):
    entries = ["192.0.2.7", "198.51.100.0/24", "gateway.example.org", "2001:db8::1"]
    found = read_settings(_settings(tmp_path, network={"mode": "allow", "entries": entries}))
    assert (found.memory_mb, found.network.mode) == (4096, "allow")
    assert list(found.network.entries) == entries


@pytest.mark.parametrize(("change", "named"), [
    ({"version": 2}, "version"), ({"memory_mb": 0}, "memory_mb"), ({"memory_mb": "4096"}, "memory_mb"),
    ({"idle_min": 5}, "idle_min"), ({"network": None}, "machine_network"),
    ({"network": {"mode": "deny", "entries": []}}, "deny"),
    ({"network": {"mode": "block", "entries": ["198.51.100.1/24"]}}, "198.51.100.1/24"),
    ({"network": {"mode": "block", "entries": ["127.1"]}}, "127.1"),
    ({"network": {"mode": "block", "entries": ["http://a.example"]}}, "http://a.example")])
def test_a_setting_that_is_wrong_is_named_and_none_is_used(tmp_path, change, named):
    with pytest.raises(RefusalError) as refused:
        read_settings(_settings(tmp_path, **change))
    assert named in refused.value.message


def test_a_damaged_key_is_not_replaced_behind_the_callers_backs(tmp_path):
    key = ensure_key(tmp_path / "c" / "key")
    assert re.fullmatch("[0-9a-f]{64}", key) and ensure_key(tmp_path / "c" / "key") == key
    (tmp_path / "c" / "key").write_text("")
    with pytest.raises(RefusalError):
        ensure_key(tmp_path / "c" / "key")


def test_the_hosts_free_memory_is_read():
    assert lifecycle.available_mb() > 0


# ---- confinement --------------------------------------------------------------------------------


@pytest.mark.parametrize("found", ["unconfined", "docker-default (enforce)",
                                   "rsched-machine (complain)", None])
def test_the_broker_starts_under_its_own_profile_alone(tmp_path, found):
    attr = tmp_path / "current"
    if found is not None:
        attr.write_text(found + "\n")
    with pytest.raises(confinement.ConfinementError, match="apparmor_parser") as refused:
        confinement.require((attr,))
    if found:
        assert found in str(refused.value)
    attr.write_text("rsched-machine (enforce)\n")
    confinement.require((attr,))


@pytest.mark.parametrize("command", ["serve", "helper"])
def test_neither_process_does_anything_before_the_check(command, monkeypatch, caplog):
    monkeypatch.setattr(confinement, "current", lambda _attrs: "unconfined")
    monkeypatch.setattr(entry.Environment, "read", lambda _env: pytest.fail("it went on"))
    assert entry.main([command]) == 78
    assert "deploy/machine/apparmor/rsched-machine" in caplog.text


@pytest.mark.parametrize("command", ["serve", "helper"])
def test_the_operators_home_comes_from_the_account_not_from_the_environment(
        command, monkeypatch, tmp_path):
    """The root helper guards the routines' roots by that home, and root's own is another."""
    (tmp_path / "account").write_text("operator\n")
    monkeypatch.setattr(entry, "ACCOUNT", tmp_path / "account")
    monkeypatch.setattr(entry.pwd, "getpwnam", lambda name: SimpleNamespace(
        pw_name=name, pw_uid=1000, pw_dir="/home/operator"))
    monkeypatch.setattr(confinement, "require", lambda: None)
    for name, value in (("HOME", "/root"), ("MACHINE_SHARE_ROOTS", "/srv"),
                        ("MACHINE_CHECKOUT", "/srv/checkout")):
        monkeypatch.setenv(name, value)
    homes: list[Path] = []
    monkeypatch.setattr(entry, "serve", lambda env: homes.append(env.home) or 0)
    monkeypatch.setattr(entry.helper, "serve", lambda env, *_: homes.append(env.home))
    entry.main([command])
    assert homes == [Path("/home/operator")]


def test_the_profile_allows_mounts_in_the_stage_alone_and_keeps_dockers_denials():
    text = (MACHINE / "apparmor" / confinement.PROFILE).read_text()
    rules = [line.strip() for line in text.splitlines() if not line.lstrip().startswith("#")]
    assert f"profile {confinement.PROFILE} flags=(attach_disconnected,mediate_deleted) {{" in rules
    stage = f"{Environment.runtime}/stage/"
    assert [r for r in rules if r.startswith("mount")] == [f"mount -> {stage},",
                                                           f"mount -> {stage}**,"]
    for kept in ("deny @{PROC}/* w,", "deny @{PROC}/sysrq-trigger rwklx,",
                 "deny @{PROC}/kcore rwklx,", "deny /sys/firmware/** rwklx,",
                 "deny /sys/kernel/security/** rwklx,"):
        assert kept in rules, kept
    assert "unconfined" not in "".join(r for r in rules if not r.startswith("signal"))


def test_the_protocol_names_every_request_and_every_state():
    text = (MACHINE / "PROTOCOL.md").read_text()
    assert f"`{', '.join(lifecycle.STATES)}`" in text
    for op in _SHAPES:
        assert f'"op": "{op}"' in text, op


#: The broker's signal handler, interrupted by itself at each of its lines in turn, as a second signal
#: can. The alarm ends a process that waits for a lock it holds.
_INTERRUPTED = """
import signal, sys
from machine.broker.__main__ import stop_asked
signal.alarm(20)
stopped = stop_asked()
handler = signal.getsignal(signal.SIGTERM)
for nth in range(1, 60):
    lines = 0
    def trace(frame, event, arg):
        global lines
        lines += event == "line"
        if lines == nth:
            sys.settrace(None)
            handler(signal.SIGTERM, None)
        return trace
    sys.settrace(trace)
    handler(signal.SIGTERM, None)
    sys.settrace(None)
    assert stopped(1)
"""


def test_a_second_stop_signal_during_the_first_still_stops_the_broker():
    """Docker's stop reaches the broker twice. A wait that never returns is a container that is
    killed with the machine in it.
    """
    env = {**os.environ, "PYTHONPATH": str(Path(entry.__file__).parents[2])}
    done = subprocess.run([sys.executable, "-c", _INTERRUPTED], env=env, timeout=40, check=False)
    assert done.returncode == 0
