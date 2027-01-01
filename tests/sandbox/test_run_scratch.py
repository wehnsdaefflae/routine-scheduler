"""The jail of a run's command has the run's scratch folder where the host's /tmp was: what the
toolchain opens, what the kernel then refuses, and what the run is told about a refused path."""

import json
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

from jail_builders import needs_landlock
from rsched.core import scratch
from rsched.sandbox import jailnotes, sandbox
from rsched.sandbox.machine import client
from rsched.sandbox.machine.place import Place
from rsched.sandbox.sandbox import SandboxPolicy


def test_with_no_run_behind_it_a_command_has_the_hosts_temporary_folders():
    _ro, rw = sandbox.toolchain()
    assert {"/tmp", "/var/tmp", tempfile.gettempdir()} <= set(rw)  # noqa: S108 — the roots under test


def test_a_runs_command_has_its_scratch_and_of_tmp_only_the_named_locks(tmp_path):
    with scratch.entered(tmp_path, "r1") as made:
        _ro, rw = sandbox.toolchain()
    assert str(made) in rw and set(sandbox.HOST_LOCKS) <= set(rw)
    assert not {"/tmp", "/var/tmp"} & set(rw)  # noqa: S108 — the roots under test


def test_a_command_in_the_machine_keeps_the_machines_own_tmp_and_is_not_sent_the_hosts(
        tmp_path, monkeypatch):
    """The scratch folder is a path of the host's. Inherited as TMPDIR by a command in the
    machine, it names a folder that is not there, and `mktemp` fails on it."""
    routine = tmp_path / "routines" / "r"
    (routine / "state").mkdir(parents=True)
    monkeypatch.setenv("MACHINE_CONTROL", str(tmp_path / "control"))
    policy = SandboxPolicy(mode="strict", own_dir=routine,
                           place=Place("routines", "r", whole=True))

    def request() -> dict:
        cmd = sandbox.wrap(["true"], policy=policy, libraries_home=tmp_path / "libraries",
                           net=True, fs_roots=True, fs_paths=())
        return json.loads("".join(cmd[3:cmd.index("--")]))

    with scratch.entered(routine, "r1") as made:
        _ro, rw = sandbox.machine_toolchain()
        sent = request()
    assert {"/tmp", "/var/tmp"} <= set(rw) and str(made) not in rw  # noqa: S108 — the guest's own
    assert sent["unset"] == list(scratch.VARS) and str(made) not in sent["spec"]["rw"]
    assert request()["unset"] == []                       # no run: the variables are the caller's


def test_the_machines_client_passes_on_every_variable_but_the_ones_named(monkeypatch):
    monkeypatch.setenv("TMPDIR", "/home/x/routines/.scratch/0123456789ab")
    monkeypatch.setenv("KEPT", "1")
    sent = client._environment(frozenset({"TMPDIR", "TEMP", "TMP"}))
    assert "TMPDIR" not in sent and sent["KEPT"] == "1"
    assert client._environment(frozenset())["TMPDIR"].endswith("0123456789ab")


def _jailed(routine: Path, code: str) -> subprocess.CompletedProcess:
    policy = SandboxPolicy(mode="strict", own_dir=routine)
    cmd = sandbox.wrap([sys.executable, "-c", code], policy=policy,
                       libraries_home=routine.parent / "libraries", net=True, fs_roots=True,
                       fs_paths=())
    return subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)


@needs_landlock
def test_the_kernel_refuses_tmp_and_opens_the_scratch_and_a_lock(tmp_path, monkeypatch):
    """The three things a run's command meets: its temporary file lands in the scratch folder
    without it naming one, the host's /tmp takes nothing, and the gate's lock can still be
    taken, which a routine that works on the scheduler does from inside its jail."""
    routine = tmp_path / "routine"
    (routine / "state").mkdir(parents=True)
    lock = tmp_path / "gate.lock"
    monkeypatch.setattr(sandbox, "HOST_LOCKS", (str(lock),))
    refused = f"/tmp/scratch-test-{uuid.uuid4().hex}"  # noqa: S108 — the write that must be refused
    code = ("import fcntl, os, sys, tempfile\n"
            "fd, name = tempfile.mkstemp(); os.close(fd); print(name)\n"
            "try:\n"
            f"    open({refused!r}, 'w').close(); print('TMP OPEN')\n"
            "except PermissionError:\n"
            "    print('tmp refused')\n"
            f"with open({str(lock)!r}, 'a') as held:\n"
            "    fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB); print('lock taken')\n")
    with scratch.entered(routine, "r1") as made:
        result = _jailed(routine, code)
    assert result.returncode == 0, result.stderr
    assert Path(result.stdout.split()[0]).parent == made
    written = Path(refused).exists()
    Path(refused).unlink(missing_ok=True)
    assert "tmp refused" in result.stdout and "lock taken" in result.stdout
    assert not written


def test_a_refused_path_under_tmp_is_answered_with_the_scratch_folder(tmp_path):
    """Landlock says only `Permission denied`. Told that the path is outside its jail, a run
    asks for a grant nobody can give; told where temporary files go, it moves the file."""
    policy = SandboxPolicy(mode="strict", own_dir=tmp_path)
    said = "PermissionError: [Errno 13] Permission denied: '/tmp/dl/part-001.rar'"
    with scratch.entered(tmp_path, "r1") as made:
        notes = jailnotes.jail_notes(policy, err=said, code=1)
        quiet = jailnotes.jail_notes(policy, err=said, code=0)
        lock = jailnotes.jail_notes(
            policy, err=f"Permission denied: '{sandbox.HOST_LOCKS[0]}'", code=1)
    assert notes["closed_tmp"]["paths"] == ["/tmp/dl/part-001.rar"]  # noqa: S108 — as printed
    assert notes["closed_tmp"]["scratch"] == str(made)
    assert "$TMPDIR" in notes["closed_tmp"]["note"] and "blocked_paths" not in notes
    assert "closed_tmp" not in quiet and "closed_tmp" not in lock
    # with no scratch in force the folder is open, and nothing is said about it
    assert "closed_tmp" not in jailnotes.jail_notes(policy, err=said, code=1)
