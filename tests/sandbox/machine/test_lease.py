"""The run's lease on the machine: opened for the run, given back while it waits and nothing of it
runs, opened again afterwards, and never replaced by the host when the machine is not there."""

from __future__ import annotations

import subprocess

import pytest
import yaml

from machine_builders import until
from machine_runs import machine_runs
from rsched.engine.loop import machinelease
from rsched.engine.loop.runtime import run_routine
from rsched.sandbox import sandbox
from rsched.sandbox.machine.lease import MachineUnavailableError, RunLease
from scripted_endpoint import finish


@pytest.fixture
def vm(monkeypatch):
    with machine_runs(monkeypatch) as found:
        yield found


def leases(vm) -> int:
    return len(vm.world.machine.leases)


def lease_of(vm) -> RunLease:
    return RunLease({"home": "routines", "slug": "alpha"}, "r1", screen=False, tree=list)


def test_it_is_given_back_for_a_wait_and_opened_again(vm):
    lease = lease_of(vm)
    first = lease.id()
    assert lease.id() == first and leases(vm) == 1
    with lease.waiting():
        until(lambda: leases(vm) == 0, "the lease's end")
    until(lambda: leases(vm) == 1, "the new lease")
    assert lease.id() != first
    lease.close()
    until(lambda: leases(vm) == 0, "the lease's end")


def test_a_wait_does_not_take_it_from_a_running_command(vm):
    lease = lease_of(vm)
    first = lease.id()
    with lease.command(), lease.waiting():
        assert lease.id() == first
    assert lease.id() == first
    lease.close()


def test_one_the_broker_ended_is_asked_for_anew(vm):
    lease = lease_of(vm)
    lease.id()
    vm.world.supervisor.stop()
    vm.world.machine.tick()
    lease.close()
    vm.gone()
    with pytest.raises(MachineUnavailableError, match="not available to this run"):
        lease.id()


def test_a_machine_run_holds_it_and_does_not_start_without_it(vm):
    ctx = vm.ctx()
    with machinelease.held(ctx, lambda: False):
        assert leases(vm) == 1
        assert sandbox.policy_for_ctx(ctx).place.lease is ctx.place.lease
        with machinelease.given_back(ctx):
            until(lambda: leases(vm) == 0, "the lease's end")
    until(lambda: leases(vm) == 0, "the lease's end")
    vm.gone()
    with (pytest.raises(RuntimeError, match=r"isolation: vm.*did not start"),
          machinelease.held(vm.ctx(), lambda: False)):
        pytest.fail("the run went on without its machine")


def test_what_was_allowed_once_is_not_part_of_the_runs_view(vm):
    """The lease outlasts the one action, and the screen shows any folder the lease names. The
    command that receives the grant names what it opens itself."""
    ctx = vm.ctx()
    own, once, now = ctx.routine.dir, vm.home / "once", vm.home / "now"
    for folder in (once, now, own / "runs" / "20260101-000000"):
        folder.mkdir(parents=True)
    (own / "main.md").write_text("# Recipe\n")
    ctx.granted_once = {f"fs-write:{once}", "runs:all", "action:write_recipe"}
    ctx.granted_now = {f"fs-read:{now}", *ctx.granted_once}
    ctx.grants = ctx.grants.with_overlay(ctx.granted_now, set())
    seen = vm.world.helper.staged
    with machinelease.held(ctx, lambda: False):
        lasting = dict(seen[20000])
        assert lasting[str(now)] == "ro" and lasting[str(own / "main.md")] == "ro"
        assert str(once) not in lasting and str(own / "runs" / "20260101-000000") not in lasting
        cmd = sandbox.wrap(["sleep", "60"], policy=sandbox.policy_for_ctx(ctx), net=True,
                           libraries_home=ctx.server.libraries_home, fs_roots=True, fs_paths=())
        with subprocess.Popen(cmd, cwd=own) as command:
            until(vm.ran, "the command")
            assert seen[20000][str(once)] == seen[20000][str(own / "main.md")] == "rw"
            assert str(own / "runs" / "20260101-000000") in seen[20000]
            command.terminate()
        until(lambda: seen[20000] == lasting, "the end of what the command was shown")


def test_a_run_that_only_has_a_screen_goes_on_without_it(vm):
    vm.gone()
    entered = []
    with machinelease.held(vm.ctx(isolation="landlock", permissions=["desktop-sessions"]),
                           lambda: False):
        entered.append(True)
    assert entered


def test_a_jailed_run_asks_the_machine_for_nothing(vm):
    ctx = vm.ctx(isolation="landlock")
    with machinelease.held(ctx, lambda: False), machinelease.given_back(ctx):
        assert vm.world.log == []


def test_a_whole_run_has_its_commands_there_under_one_lease(vm, scripted):
    """From the engine's own start to its end: the script of a turn runs in the machine, and the
    lease ends with the run."""
    home = vm.server.routines_home / "alpha"
    (home / "scripts").mkdir()
    (home / "scripts" / "note.py").write_text(
        '"""note — a test script.\n\nusage: note\n"""\nopen("state/noted", "w").write("x")\n')
    (home / "state").mkdir()
    (home / "main.md").write_text("# Recipe\n\nDo it.\n")
    (home / "routine.yaml").write_text(yaml.safe_dump(
        {"slug": "alpha", "description": "d", "isolation": "vm",
         "budgets": {"max_turns": 6, "max_wall_clock_min": 5, "ask_timeout_min": 1}}))
    scripted([{"say": "Noting.", "kind": "script", "name": "note", "args": []}, finish()])
    status, _ = run_routine(home, vm.server, run_ts="20260708-070000")
    assert status == "ok" and (home / "state" / "noted").is_file()
    assert vm.ran()
    until(lambda: leases(vm) == 0, "the lease's end")
    vm.gone()
    with pytest.raises(RuntimeError, match="isolation: vm"):
        run_routine(home, vm.server, run_ts="20260708-080000")
