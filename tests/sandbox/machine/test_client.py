"""The command that stands in for one in the machine, run as `process.run_jailed` runs any other:
its output, its end and the caller's stop arrive as if the command had been run here, and what
nobody saw end is never called done."""

from __future__ import annotations

import signal
import subprocess
import sys

import pytest

from machine_runs import machine_runs
from rsched.sandbox import landlock, sandbox
from rsched.sandbox.machine import client
from rsched.sandbox.machine import settings as machine_settings


@pytest.fixture
def vm(monkeypatch):
    with machine_runs(monkeypatch) as found:
        yield found


def start(vm, script: str) -> subprocess.Popen:
    ctx = vm.ctx()
    cmd = sandbox.wrap(["sh", "-c", script], policy=sandbox.policy_for_ctx(ctx), net=True,
                       libraries_home=ctx.server.libraries_home, fs_roots=True, fs_paths=())
    return subprocess.Popen(cmd, cwd=ctx.routine.dir, text=True, env={"PATH": "/usr/bin:/bin"},
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def test_output_directory_environment_and_exit_status(vm):
    done = start(vm, "pwd; echo $PATH; echo no >&2; exit 7")
    out, err = done.communicate(timeout=60)
    assert out.splitlines() == [str(vm.world.routine("alpha")), "/usr/bin:/bin"]
    assert (err, done.returncode) == ("no\n", 7)


def test_a_command_that_a_signal_ended_ends_so_here(vm):
    done = start(vm, "kill -KILL $$")
    done.communicate(timeout=60)
    assert done.returncode == -signal.SIGKILL


def test_the_callers_stop_reaches_the_command(vm):
    done = start(vm, "trap 'echo cleaned; exit 5' TERM; echo ready; while :; do sleep 0.05; done")
    assert done.stdout.readline() == "ready\n"
    done.terminate()
    out, _ = done.communicate(timeout=60)
    assert (out, done.returncode) == ("cleaned\n", 5)


def test_a_machine_that_dies_leaves_the_effects_unknown(vm):
    done = start(vm, "echo ready; sleep 60")
    assert done.stdout.readline() == "ready\n"
    vm.world.supervisor.stop()
    _, err = done.communicate(timeout=60)
    assert done.returncode == client.EXIT_EFFECTS_UNKNOWN
    assert "not run" not in err and not landlock.refusal(done.returncode, err)


def test_a_broker_that_is_not_there_is_the_jails_own_refusal(vm):
    vm.gone()
    done = start(vm, "echo ran")
    out, err = done.communicate(timeout=60)
    assert out == "" and landlock.refusal(done.returncode, err)


def test_it_needs_nothing_of_the_project():
    done = subprocess.run([sys.executable, "-I", "-S", client.__file__, "{}", "--", "true"],
                          check=False, capture_output=True, text=True, timeout=60)
    assert "KeyError: 'control'" in done.stderr


def test_the_settings_the_broker_reads_are_the_instances(vm):
    vm.server.machine_memory_mb = 8192
    assert machine_settings.publish(vm.server)
    assert not machine_settings.publish(vm.server)          # nothing changed
    assert vm.world.machine.settings().memory_mb == 8192
    vm.server.machine_network = None
    machine_settings.publish(vm.server)
    assert client.ask(client.control_dir(), "state", timeout=10).get("settings_error")


def test_nothing_is_written_where_no_machine_is_installed(vm, monkeypatch, tmp_path):
    monkeypatch.setenv("MACHINE_CONTROL", str(tmp_path / "absent"))
    assert not machine_settings.publish(vm.server)
    assert not (tmp_path / "absent").exists()
