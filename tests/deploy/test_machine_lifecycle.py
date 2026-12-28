"""When the one virtual machine runs (deploy/machine/broker): started for the first lease, suspended
after the last, booted clean when its snapshot may not be used, and what everybody is told when it
is lost."""

from __future__ import annotations

import stat
import threading

import pytest
from machine.broker.guest import GuestLostError, GuestRefusedError

from machine_builders import ALPHA, BETA, World, machine_world, output, until


@pytest.fixture
def world(monkeypatch):
    with machine_world(monkeypatch) as made:
        yield made


def _granted(caller) -> dict:
    reply = caller.next()
    assert reply is not None and reply.get("ok"), reply
    return reply


def _refused(caller) -> dict:
    reply = caller.next()
    assert reply is not None and "error" in reply, reply
    return reply["error"]


def _use_and_suspend(world: World) -> None:
    run = world.run()
    _granted(run)
    run.close()
    world.suspend()
    assert world.machine.state == "suspended"


def test_the_first_lease_boots_and_the_last_ones_end_suspends_after_the_idle_time(world):
    assert world.state()["state"] == "off"
    run = world.run()
    _granted(run)
    assert world.machine.state == "running"
    world.clock.now += 3600
    world.machine.tick()
    assert world.machine.state == "running", "a long model turn is not idleness"
    run.close()
    until(lambda: not world.machine.leases)
    world.clock.now += 5 * 60 - 1
    world.machine.tick()
    assert world.machine.state == "running"
    world.clock.now += 1
    world.machine.tick()
    state = world.state()
    assert (state["state"], state["needed_by"]) == ("suspended", [])
    assert state["last_suspend"]["at"] == world.clock.now


def test_every_kind_of_open_connection_keeps_the_machine(world):
    for ask, kind in ((world.run, "run"), (world.viewer, "viewer"),
                      (lambda: world.call("sleep 60"), "call")):
        caller = ask()
        assert caller.next() is not None
        world.clock.now += 3600
        world.machine.tick()
        assert world.machine.state == "running", kind
        assert [row["kind"] for row in world.state()["needed_by"]] == [kind]
        caller.close()
        until(lambda: not world.machine.leases)


def test_a_command_that_arrives_during_a_suspend_waits_for_the_resume(world):
    """"Nobody needs it" and "begin to suspend" are one step: the command either prevents the
    suspend or sees it whole, and never runs in a machine that is being saved."""
    run = world.run()
    _granted(run)
    run.close()
    until(lambda: not world.machine.leases)
    gate = world.hypervisor.gates["save"] = threading.Event()
    suspending = threading.Thread(target=world.suspend)
    suspending.start()
    until(lambda: world.machine.state == "suspending")
    call = world.call("echo after")
    assert call.wire.recv() == {"waiting": "the machine is suspending"}
    assert "guest run 20000" not in world.log
    gate.set()
    suspending.join()
    frames = call.rest()
    assert output(frames) == "after\n" and frames[-1] == {"exit": {"code": 0, "signal": None}}
    assert world.log.index("save") < world.log.index("restore") < world.log.index("guest run 20000")


def test_a_log_off_takes_everything_out_of_the_guest_in_order_before_it_is_saved(world):
    """A folder that is attached when the guest is saved is dead afterwards and hangs its next
    pause, so the order is not a matter of taste."""
    run = world.run()
    _granted(run)
    del world.log[:]
    run.close()
    world.suspend()
    assert world.log == [
        "guest end_user 20000", "guest unmount_tree 20000", "detach tree-20000", "unserve 20000",
        "unstage 20000", "guest logoff 20000", "detach home-20000", "save"]


def test_a_resume_sets_the_guests_clock_before_anything_else(world):
    _use_and_suspend(world)
    world.clock.now += 7200
    del world.log[:]
    _granted(world.run())
    assert world.log[:2] == ["restore", "guest set_clock"]
    assert world.supervisor.clock == world.clock.now


def test_a_snapshot_is_private_and_good_for_one_use(world):
    _use_and_suspend(world)
    snapshot = world.env.state / "snapshot"
    assert stat.S_IMODE(snapshot.stat().st_mode) == 0o700
    assert {stat.S_IMODE(f.stat().st_mode) for f in snapshot.iterdir()} == {0o600}
    _granted(world.run())
    assert not snapshot.exists(), "the memory it held is not left on the disk"


@pytest.mark.parametrize("change", ["image", "size", "age", "marker"])
def test_a_snapshot_that_does_not_fit_gives_a_clean_boot(world, change):
    _use_and_suspend(world)
    if change == "image":
        (world.env.image / "image-id").write_text("image 2")
    elif change == "size":
        world.settings(memory_mb=2048)
    elif change == "age":
        world.clock.now += 24 * 3600
    else:
        (world.env.state / "snapshot" / "READY.json").unlink()
    del world.log[:]
    _granted(world.run())
    assert "restore" not in world.log and "boot" in world.log
    assert not (world.env.state / "snapshot").exists()


def test_a_restore_that_fails_boots_clean_and_says_so(world):
    _use_and_suspend(world)
    world.hypervisor.fail["restore"] = "the memory file is damaged"
    _granted(world.run())
    assert world.log[-1] != "restore" and world.machine.state == "running"
    error = world.state()["last_error"]
    assert "the memory file is damaged" in error
    assert "[serial.log] the last words" in error, "the clean boot empties the log it was in"


def test_the_daily_clean_boot_waits_for_a_moment_without_users(world):
    first = world.run()
    _granted(first)
    world.clock.now += 25 * 3600
    second = world.run(BETA)
    _granted(second)
    assert world.log.count("boot") == 1, "somebody is using it"
    first.close()
    second.close()
    until(lambda: not world.machine.leases)
    _granted(world.run())
    assert world.log.count("boot") == 2 and "restore" not in world.log


def test_a_broker_that_starts_over_a_suspended_machine_resumes_it(world):
    _use_and_suspend(world)
    world.close()
    world.clock.now += 60
    world.start()
    state = world.state()
    assert (state["state"], state["since"]) == ("suspended", world.clock.now - 60)
    _granted(world.run())
    assert world.log.count("restore") == 1


def test_a_machine_lost_mid_command_has_unknown_effects_and_is_not_rerun(world):
    run = world.run()
    lease = _granted(run)["lease"]
    call = world.call("echo begun; sleep 60", lease=lease)
    assert call.next() == {"started": True}
    assert call.next() is not None
    world.hypervisor.kill()
    error = _refused(call)
    assert (error["code"], error["effects"]) == ("lost", "unknown")
    world.machine.tick()
    ended = run.next()
    assert ended is not None and (ended["event"], ended["why"]) == ("ended", "lost")
    until(lambda: not world.machine.leases)
    assert [r["op"] for r in world.supervisor.asked].count("run") == 1
    assert world.machine.state == "off"
    until(lambda: "unserve 20000" in world.log and "unstage 20000" in world.log)


def test_a_guest_that_dies_as_the_command_arrives_leaves_its_effects_unknown(world):
    """No `started` came back, and the command may have begun all the same."""
    world.supervisor.vanish.add("run")
    error = _refused(world.call("true"))
    assert (error["code"], error["effects"]) == ("lost", "unknown")


def test_a_second_loss_leaves_it_to_the_operator(world):
    world.hypervisor.fail["boot"] = "no such device"
    first = _refused(world.run())
    assert first["code"] == "unavailable" and "no such device" in first["message"]
    assert "the last words" in first["message"], "the console's end says why a guest did not start"
    assert world.machine.state == "off"
    assert _refused(world.run())["code"] == "unavailable"
    assert world.machine.state == "failed"
    boots = world.log.count("boot")
    assert _refused(world.run())["code"] == "failed"
    assert world.log.count("boot") == boots
    world.hypervisor.fail.clear()
    assert world.ask("power_off").next() == {"ok": True}
    assert world.machine.state == "off"
    _granted(world.run())


def test_a_guest_that_hangs_as_it_starts_is_given_up_in_time(world, monkeypatch):
    """Each try may take its own few seconds, which count."""
    def silent(op, **_request):
        world.clock.now += 5
        raise GuestLostError(f"{op}: no answer in time")

    monkeypatch.setattr(world.machine.guest, "ask", silent)
    began = world.clock.now
    assert "did not answer" in _refused(world.run())["message"]
    assert world.clock.now - began < 130


def test_memory_the_container_may_not_use_is_refused_before_the_machine_starts(world):
    """The host's free memory is the figure a container is shown, and it is not the one that
    kills: the container's own ceiling is. A machine asked for more than that used to pass the
    host check, start, and be killed mid-run — which the broker can only read afterwards as a
    hypervisor that ended by itself.
    """
    world.ceiling_mb = 2048
    world.settings(memory_mb=4096)
    error = _refused(world.run())
    assert error["code"] == "unavailable"
    assert "2048" in error["message"] and "RSCHED_MACHINE_MEM_LIMIT" in error["message"]
    assert world.machine.state == "off", "nothing was started"


def test_only_the_machine_containers_own_broker_reads_a_ceiling(world):
    """A Machine stood up outside the machine container is in a cgroup that says nothing about
    the machine, so no ceiling is read there — the broker of the machine container passes the
    reader in, and nobody else does.
    """
    assert world.ceiling_mb is None, "the world is not the machine container"
    world.settings(memory_mb=4096)
    _granted(world.run())
    assert world.machine.state == "running"


def test_a_guest_that_refuses_with_a_reason_is_not_reported_as_silence(world, monkeypatch):
    """The supervisor refuses `hello` with its reason while it cannot log users in, and one of
    those reasons is permanent — a guest whose kernel's Landlock is too old, the risk unit 0
    measured. Retrying is still right, but the words must reach the operator.
    """
    def says_why(op, **_request):
        world.clock.now += 5
        raise GuestRefusedError("the guest's kernel has Landlock ABI 2, and 4 is needed")

    monkeypatch.setattr(world.machine.guest, "ask", says_why)
    message = _refused(world.run())["message"]
    assert "did not answer" in message
    assert "Landlock ABI 2" in message, "the diagnosis must survive the timeout"


def test_one_failed_start_answers_everybody_who_waited_for_it(world):
    gate = world.hypervisor.gates["boot"] = threading.Event()
    world.hypervisor.fail["boot"] = "no such device"
    callers = [world.run(ALPHA), world.run(BETA)]
    until(lambda: len(world.machine.leases) == 2)
    gate.set()
    assert [_refused(c)["code"] for c in callers] == ["unavailable", "unavailable"]
    assert world.log.count("boot") == 1


def test_a_host_without_memory_is_waited_for_and_then_named(world):
    world.free_mb = 1000
    began = world.clock.now
    error = _refused(world.run())
    assert error["code"] == "unavailable" and "1000 MB" in error["message"]
    assert world.clock.now - began == 120
    assert world.machine.state == "off" and "boot" not in world.log


def test_powering_off_ends_every_lease_with_its_reason(world):
    run, viewer = world.run(), world.viewer(BETA)
    lease = _granted(run)["lease"]
    _granted(viewer)
    call = world.call("sleep 60", lease=lease)
    assert call.next() == {"started": True}
    assert world.ask("power_off").next() == {"ok": True}
    for caller in (run, viewer):
        ended = caller.next()
        assert ended is not None and ended["why"] == "power_off"
    left = call.rest()
    assert (left[-1]["error"]["code"], left[-1]["error"]["effects"]) == ("lost", "unknown")
    assert "the operator powered the machine off" in left[-1]["error"]["message"]
    assert world.machine.state == "off" and "save" not in world.log


@pytest.mark.parametrize("needed", [False, True])
def test_a_container_that_stops_suspends_an_unused_machine_and_shuts_a_used_one_down(world, needed):
    run = world.run()
    _granted(run)
    if not needed:
        run.close()
        until(lambda: not world.machine.leases)
    world.machine.close()
    if needed:
        ended = run.next()
        assert ended is not None and ended["why"] == "stopping"
    assert world.machine.state == ("off" if needed else "suspended")
    assert ("power off" in world.log, "save" in world.log) == (needed, not needed)
    assert _refused(world.run())["code"] == "unavailable"


def test_a_user_who_cannot_be_logged_off_keeps_the_machine_from_being_saved(world):
    """A folder still mounted in the guest would hang it after a resume."""
    run = world.run()
    _granted(run)
    world.supervisor.refuse["unmount_tree"] = "target is busy"
    run.close()
    until(lambda: not world.machine.leases)
    assert "target is busy" in world.state()["last_error"]
    assert "unserve 20000" not in world.log, "a folder without its daemon hangs its readers"
    world.machine.tick()
    assert world.machine.state == "off"
    assert "save" not in world.log and "power off" in world.log
    world.supervisor.refuse.clear()
    _granted(world.run())


def test_a_guest_that_is_gone_is_not_asked_again_for_every_user(world, monkeypatch):
    """Each request takes as long as a silent guest is waited for, and the stop grace is short."""
    _granted(world.run())
    _granted(world.run(BETA))
    asked = []

    def silent(op, **request):
        asked.append((op, request["uid"]))
        raise GuestLostError(f"{op}: no answer in time")

    monkeypatch.setattr(world.sessions.guest, "ask", silent)
    monkeypatch.setattr(world.machine, "lost", lambda *_: None)     # as while the machine stops
    world.sessions.log_off_all()
    assert asked == [("end_user", 20000)]
    world.sessions.log_off_all()
    assert asked == [("end_user", 20000), ("end_user", 20001)]
    world.machine.close()
    assert len(asked) == 2 and not world.sessions.anybody()
    assert {"unserve 20000", "unserve 20001", "power off"} <= set(world.log)


def test_a_suspend_that_fails_ends_the_machine_and_the_next_use_boots(world):
    run = world.run()
    _granted(run)
    run.close()
    world.hypervisor.fail["save"] = "no space left on device"
    world.suspend()
    state = world.state()
    assert state["state"] == "off" and "no space left" in state["last_error"]
    assert not (world.env.state / "snapshot").exists()
    _granted(world.run())
    assert world.log.count("boot") == 2
