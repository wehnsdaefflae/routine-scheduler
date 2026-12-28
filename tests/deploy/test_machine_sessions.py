"""Who is logged in to the virtual machine, what each user sees there and how a command runs
(deploy/machine/broker), over the broker's own socket."""

from __future__ import annotations

import json
import select
import socket
import stat
import threading
import time

import pytest

from machine_builders import ALPHA, BETA, Caller, World, machine_world, output, until
from rsched.sandbox.machine import lease

from machine.broker import links, server  # isort: skip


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


def _entry(path, mode: str, **more: object) -> dict:
    return {"path": str(path), "mode": mode, **more}


def _paths_told(world: World) -> list[str]:
    """The folders the guest was last told to show."""
    return [r for r in world.supervisor.asked if "paths" in r][-1]["paths"]


# ---- the door -------------------------------------------------------------------------------


def test_only_the_holder_of_the_key_is_answered(world):
    door = world.env.control / "b.sock"
    for key in ("", "0" * 64, "é"):
        caller = Caller(door, key, {"op": "state", "protocol": 1})
        assert _refused(caller)["code"] == "unauthorised"
        caller.close()
    for file in (door, world.env.control / "key"):
        assert stat.S_IMODE(file.stat().st_mode) == 0o600


def test_who_shows_no_key_costs_the_broker_little_and_keeps_nobody_out(world, monkeypatch):
    """Any jailed command can connect: it has the operator's uid and no rule against it. What the
    broker held for it would come out of the machine's own memory."""
    monkeypatch.setattr(server, "STRANGERS_MAX", 3, raising=False)
    path = str(world.env.control / "b.sock")
    silent = [socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) for _ in range(6)]
    try:
        for sock in silent:
            sock.connect(path)
        until(lambda: len(select.select(silent, [], [], 0)[0]) == 3, "the end of those too many")
        assert world.state()["state"] == "off", "the holder of the key is answered all the same"
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as talker:
            talker.settimeout(5)
            talker.connect(path)
            talker.sendall(b"x" * 1000)         # a line that is no key is not read to its end
            assert json.loads(talker.recv(4096))["error"]["code"] == "unauthorised"
    finally:
        for sock in silent:
            sock.close()


@pytest.mark.parametrize("message", [
    {"op": "reboot"}, {"op": ["run"]}, {"op": "state", "verbose": True}, {"op": "viewer"},
    {"op": "viewer", "user": "alpha"}, {"op": "state", "protocol": 2},
    {"op": "viewer", "user": {"home": "etc", "slug": "alpha"}},
    {"op": "viewer", "user": {"home": "routines", "slug": "../alpha"}},
    {"op": "run", "user": ALPHA, "run_id": "r", "screen": 1, "tree": []},
    {"op": "run", "user": ALPHA, "run_id": "r", "screen": False,
     "tree": [{"path": "/home/../etc", "mode": "ro"}]},
    {"op": "call", "user": ALPHA, "lease": None, "argv": [], "cwd": "/", "env": {}, "spec": {},
     "screen": False, "tree": []},
])
def test_a_request_of_another_shape_is_refused_and_starts_nothing(world, message):
    caller = Caller(world.env.control / "b.sock", world.key, {"protocol": 1, **message})
    world.callers.append(caller)
    assert _refused(caller)["code"] == "bad_request"
    assert world.machine.state == "off"


def test_a_line_that_is_no_json_is_answered(world):
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    with sock:
        sock.connect(str(world.env.control / "b.sock"))
        sock.sendall(f"{world.key}\nhello\n".encode())
        assert json.loads(sock.recv(4096))["error"]["code"] == "bad_request"


# ---- users ----------------------------------------------------------------------------------


def test_a_user_is_logged_in_with_its_first_lease_and_off_with_its_last(world):
    first, second = world.run(run_id="r1"), world.run(run_id="r2")
    assert _granted(first)["uid"] == _granted(second)["uid"] == 20000
    assert world.log[2:8] == ["attach home-20000", "guest login 20000", "bind 20000",
                              "serve 20000", "attach tree-20000", "guest mount_tree 20000"]
    first.close()
    until(lambda: len(world.machine.leases) == 1)
    assert "guest end_user 20000" not in world.log
    second.close()
    until(lambda: not world.machine.leases)
    assert "guest logoff 20000" in world.log and world.log.count("guest login 20000") == 1


def test_a_uid_is_kept_and_never_given_again(world):
    for user in (ALPHA, BETA):
        caller = world.viewer(user)
        _granted(caller)
        if user is ALPHA:
            busy = world.ask("forget_user", user=ALPHA)
            assert _refused(busy)["code"] == "busy"
        caller.close()
    until(lambda: not world.machine.leases)
    home = world.env.state / "homes" / "routines--alpha.img"
    assert stat.S_IMODE(home.stat().st_mode) == 0o600
    assert world.ask("forget_user", user=ALPHA).next() == {"ok": True, "forgotten": True}
    assert world.ask("forget_user", user=ALPHA).next() == {"ok": True, "forgotten": False}
    assert not home.exists()
    assert _granted(world.run(BETA))["uid"] == 20001
    assert _granted(world.run(ALPHA))["uid"] == 20002


def test_a_register_of_users_that_cannot_be_read_is_not_begun_anew(world):
    """A new one would hand out uids that already own files."""
    register = world.env.state / "users.json"
    register.write_text("{")
    assert "users.json" in _refused(world.run())["message"]
    assert register.read_text() == "{"


def test_a_log_in_that_fails_is_undone(world):
    world.supervisor.refuse["mount_tree"] = "no such device"
    error = _refused(world.run())
    assert error["code"] == "refused" and "no such device" in error["message"]
    until(lambda: not world.machine.leases)
    assert world.hypervisor.devices == set() and world.helper.staged == {}
    world.supervisor.refuse.clear()
    _granted(world.run())


# ---- folders --------------------------------------------------------------------------------


def test_a_user_sees_what_its_open_leases_name_and_no_longer_than_they_are_open(world):
    own, extra = world.routine("alpha"), world.home / "extra"
    extra.mkdir()
    (own / "state").mkdir()
    (own / "routine.yaml").write_text("x")
    run = world.run(tree=[_entry(own, "list"), _entry(own / "state", "rw"),
                          _entry(own / "routine.yaml", "ro"),
                          _entry(own / "gone", "rw", optional=True)])
    lease = _granted(run)["lease"]
    base = {str(own): "list", str(own / "state"): "rw", str(own / "routine.yaml"): "ro"}
    assert world.helper.staged[20000] == base
    assert _paths_told(world) == [str(own)], "what is beneath a folder comes with it"
    call = world.call("sleep 60", lease=lease, tree=[_entry(extra, "ro")])
    assert call.next() == {"started": True}
    assert world.helper.staged[20000] == {**base, str(extra): "ro"}
    assert _paths_told(world) == [str(extra), str(own)]
    del world.log[:]
    call.close()
    until(lambda: len(world.machine.leases) == 1)
    assert world.helper.staged[20000] == base
    assert world.log.index("guest update_tree 20000") < world.log.index("unbind 20000"), \
        "the guest lets go before the host takes it away"


def test_a_folder_that_cannot_be_shared_is_refused_by_name_and_harms_no_other_lease(world):
    own = world.routine("alpha")
    run = world.run(tree=[_entry(own, "list")])
    _granted(run)
    error = _refused(world.call("true", tree=[_entry(world.home / "nowhere", "ro")]))
    assert error["code"] == "refused" and str(world.home / "nowhere") in error["message"]
    assert output(world.call("echo still here").rest()) == "still here\n"
    assert world.helper.staged[20000] == {str(own): "list"}


def test_a_file_that_was_written_anew_is_shown_anew(world):
    """The engine replaces a file by renaming another into its place. A bind holds the old one,
    which the commands of the run would go on reading."""
    ledger = world.routine("alpha") / "LEDGER.md"
    ledger.write_text("old")
    tree = [_entry(ledger, "rw")]
    lease = _granted(world.run(tree=tree))["lease"]
    fresh = ledger.with_name("fresh")
    fresh.write_text("new")
    fresh.replace(ledger)
    world.call("true", lease=lease).rest()
    assert (world.helper.stage_dir(20000) / str(ledger)[1:]).read_text() == "new"


def test_a_folder_whose_mask_fell_off_is_masked_again(world):
    """A `list` hides the rest of a folder only while its own directory lies over the host's."""
    big = world.home / "big"
    (big / "masked").mkdir(parents=True)
    lease = _granted(world.run(tree=[_entry(big / "masked", "list")]))["lease"]
    stage = world.helper.stage_dir(20000) / str(big)[1:]
    del world.log[:]
    world.call("true", lease=lease).rest()
    assert "bind 20000" not in world.log
    stage.parent.mkdir(parents=True, exist_ok=True)
    if stage.exists():
        stage.rmdir()
    stage.symlink_to(big)               # the operator's own folder shows through
    world.call("true", lease=lease).rest()
    assert "unbind 20000" in world.log and "bind 20000" in world.log


# ---- commands -------------------------------------------------------------------------------


def test_a_command_gives_back_its_output_and_its_exit(world):
    frames = world.call("echo out; echo err >&2; exit 3").rest()
    assert frames[0] == {"started": True}
    assert (output(frames), output(frames, "stderr")) == ("out\n", "err\n")
    assert frames[-1] == {"exit": {"code": 3, "signal": None}}
    asked = next(r for r in world.supervisor.asked if r["op"] == "run")
    assert (asked["uid"], asked["spec"]) == (20000, {"net": True})


def test_a_command_hears_last_what_the_network_rule_kept_from_it(world):
    """Its own user's alone, and only what happened while it ran."""
    lease_of = _granted(world.run())["lease"]
    told = next(r for r in world.supervisor.asked if r["op"] == "login")
    row = {"from": told["commands"], "to": "pypi.org", "port": "", "at": world.clock.now}
    world.helper.unread.append({**row, "to": "earlier.example"})
    world.supervisor.gates["run"] = gate = threading.Event()
    call = world.call("true", lease=lease_of)
    until(lambda: any(r["op"] == "run" for r in world.supervisor.asked))
    world.helper.unread += [row, {**row, "from": "192.168.249.99", "to": "other.example"}]
    gate.set()
    frames = call.rest()
    assert frames[-2:] == [{"blocked": ["pypi.org"]}, {"exit": {"code": 0, "signal": None}}]
    shown = world.ask("state").next()["network"]
    assert {r["to"] for r in shown["blocked"]} == {"earlier.example", "pypi.org"}
    assert shown["blocked_error"] == ""


def test_every_user_has_an_address_of_its_own_on_both_links(world, monkeypatch):
    """A place goes back to the end of the row, so what answers late meets nobody new."""
    monkeypatch.setattr(links, "PLACES", range(2, 5))
    world.sessions._last_place = 4
    users = {slug: {"home": "routines", "slug": slug} for slug in ("gamma", "delta")}
    first = world.run()
    _granted(first)
    _granted(world.run(BETA))

    def told() -> list[tuple[str, str]]:
        return [(r["commands"], r["screens"]) for r in world.supervisor.asked if r["op"] == "login"]

    assert told() == [("192.168.249.2", "192.168.249.130"), ("192.168.249.3", "192.168.249.131")]
    first.close()
    until(lambda: "guest logoff 20000" in world.log)
    _granted(world.run(users["gamma"]))
    _granted(world.run())
    assert [own for own, _ in told()[2:]] == ["192.168.249.4", "192.168.249.2"]
    assert "no address" in _refused(world.run(users["delta"]))["message"]


def test_term_reaches_the_command_and_its_answer_comes_back(world):
    call = world.call("trap 'echo cleaned; exit 7' TERM; echo ready; while :; do sleep 0.05; done")
    assert call.next() == {"started": True}
    assert output([call.next()]) == "ready\n"
    call.wire.send({"signal": "TERM"})
    frames = call.rest()
    assert output(frames) == "cleaned\n" and frames[-1] == {"exit": {"code": 7, "signal": None}}


def test_a_command_that_ignores_term_is_killed_after_the_grace(world, monkeypatch):
    monkeypatch.setattr("machine.broker.calls.TERM_GRACE_S", 0.1)
    call = world.call("trap '' TERM; echo ready; while :; do sleep 0.05; done")
    assert call.next() == {"started": True}
    assert output([call.next()]) == "ready\n"
    call.wire.send({"signal": "TERM"})
    assert call.rest()[-1] == {"exit": {"code": None, "signal": 9}}
    assert [e for e in world.log if e.startswith("signal")] == ["signal TERM", "signal KILL"]


def test_a_stop_that_comes_before_the_command_began_prevents_it(world):
    gate = world.hypervisor.gates["boot"] = threading.Event()
    call = world.call("true")
    assert call.wire.recv() == {"waiting": "the machine is starting"}
    until(lambda: "boot" in world.log)
    call.wire.send({"signal": "TERM"})
    until(lambda: all(lease.over.is_set() for lease in world.machine.leases.values()))
    gate.set()
    assert _refused(call)["effects"] == "none"
    assert "guest run 20000" not in world.log


def test_an_error_after_the_command_began_does_not_say_that_nothing_ran(world):
    world.supervisor.gives_up = "processes [7] did not end when they were killed"
    call = world.call("true")
    assert call.next() == {"started": True}
    error = _refused(call)
    assert (error["code"], error["effects"]) == ("lost", "unknown") and "[7]" in error["message"]
    world.supervisor.gives_up, world.supervisor.refuse = "", {"run": "no such folder"}
    error = _refused(world.call("true"))
    assert (error["code"], error["effects"]) == ("refused", "none")
    assert world.machine.state == "running", "one command's accident is not the machine's loss"


def test_a_caller_that_is_gone_takes_its_command_along(world):
    call = world.call("sleep 60")
    assert call.next() == {"started": True}
    call.close()
    until(lambda: not world.supervisor.children, "the command's end")
    until(lambda: not world.machine.leases)


def test_a_killed_engine_ends_its_commands_before_the_resumed_run_gets_its_lease(world):
    run = world.run(run_id="r1")
    lease = _granted(run)["lease"]
    call = world.call("sleep 60", lease=lease)
    assert call.next() == {"started": True}
    other = world.call("sleep 60")               # a gate's command, of no run
    assert other.next() == {"started": True}
    run.close()
    _granted(world.run(run_id="r1"))
    assert len(world.supervisor.children) == 1, "the old run's command is gone, the gate's is not"
    left = call.rest()[-1]
    assert left == {"exit": {"code": None, "signal": 9}}
    assert _refused(world.call("true", lease=lease))["code"] == "refused"


def test_a_lease_serves_only_the_user_it_was_given_to(world):
    lease = _granted(world.run(ALPHA))["lease"]
    assert _refused(world.call("true", BETA, lease=lease))["code"] == "refused"


def test_one_users_commands_do_not_wait_for_anothers(world):
    slow = world.call("sleep 60", ALPHA)
    assert slow.next() == {"started": True}
    assert output(world.call("echo quick", BETA).rest()) == "quick\n"


# ---- screens --------------------------------------------------------------------------------


def test_a_viewer_reaches_the_screen_by_a_token_that_dies_with_it(world):
    viewer = world.viewer()
    token = _granted(viewer)["token"]
    door = world.env.state / "run" / "screens" / token
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as rfb:
        rfb.settimeout(10)
        rfb.connect(str(door))
        rfb.sendall(b"rfb 003")
        assert rfb.recv(64) == b"RFB 003"
        viewer.close()
        assert rfb.recv(64) == b"", "the log-off ends the picture"
    until(lambda: not door.exists())
    until(lambda: not world.machine.leases)
    assert _granted(world.viewer())["token"] != token


def test_a_screen_opened_after_a_suspend_is_a_new_one_with_a_new_token(world):
    """The console's viewer IGNORES an unchanged key, so a token that survived a suspend would
    leave the operator looking at a frame dialled to a screen that is gone. Two mechanisms carry
    the rule — the log-off forgets the screen, and the resumed guest no longer has it — so it is
    pinned here over the whole suspend rather than at either seam.
    """
    run, viewer = world.run(screen=True), world.viewer()
    _granted(run)
    token = _granted(viewer)["token"]
    run.close()
    viewer.close()                      # a viewer lease keeps the machine awake too
    until(lambda: not world.machine.leases)
    world.suspend()
    assert world.machine.state == "suspended"
    after = _granted(world.run(screen=True))
    assert after["screen_error"] == ""
    assert world.state()["users"][0]["screen"]["token"] != token
    assert _granted(world.viewer())["token"] != token


def test_a_run_has_its_screen_from_the_start_and_a_viewer_shares_it(world):
    assert _granted(world.run(screen=True))["screen_error"] == ""
    token = world.state()["users"][0]["screen"]["token"]
    assert _granted(world.viewer())["token"] == token
    assert world.log.count("guest start_screen 20000") == 1


def test_one_screen_too_many_closes_the_longest_unused_and_never_one_in_use(world):
    world.settings(max_screens=2)
    gamma, delta = ({"home": "routines", "slug": slug} for slug in ("gamma", "delta"))
    for user in (ALPHA, BETA):          # logged in, with a screen that nobody holds any more
        _granted(world.run(user))
        viewer = world.viewer(user)
        _granted(viewer)
        world.clock.now += 10
        viewer.close()
        until(lambda: not any((row["screen"] or {}).get("in_use")
                              for row in world.state()["users"]))
    _granted(world.run(gamma, screen=True))
    assert "guest stop_screen 20000" in world.log and "guest stop_screen 20001" not in world.log
    _granted(world.viewer(BETA))
    reply = _granted(world.run(delta, screen=True))
    assert "routines/gamma" in reply["screen_error"], "the run goes on and is told why it has none"
    assert _refused(world.call("true", ALPHA, screen=True))["code"] == "busy"
    assert _refused(world.viewer(delta))["code"] == "busy"
    assert "guest stop_screen 20002" not in world.log, "a live run's screen is never taken"


def test_a_screen_a_command_brought_back_is_its_runs_until_the_run_ends(world):
    world.settings(max_screens=1)
    run = world.run(ALPHA, screen=True)
    lease = _granted(run)["lease"]
    _granted(world.run(ALPHA, run_id="other"))      # the user stays when the first run ends
    world.ask("end_screen", user=ALPHA).next()
    world.call("true", ALPHA, lease=lease, screen=True).rest()
    until(lambda: len(world.machine.leases) == 2)
    assert _refused(world.viewer(BETA))["code"] == "busy"
    run.close()
    until(lambda: len(world.machine.leases) == 1)
    _granted(world.viewer(BETA))


def test_a_screen_that_is_slow_to_open_holds_up_nobody_elses_end(world):
    """A user decides how long its own session takes, and can have it opened again and again."""
    beta = world.run(BETA)
    uid = _granted(beta)["uid"]
    gate = world.supervisor.gates["start_screen"] = threading.Event()
    slow = world.run(ALPHA, screen=True)
    until(lambda: any(e.startswith("guest start_screen") for e in world.log))
    beta.close()
    until(lambda: f"guest logoff {uid}" in world.log, "the other user's log-off")
    gate.set()
    assert _granted(slow)["screen_error"] == ""


def test_a_screen_nobody_waited_for_is_not_left_open_uncounted(world):
    _granted(world.run(ALPHA))              # the user stays logged in
    gate = world.supervisor.gates["start_screen"] = threading.Event()
    viewer = world.viewer(ALPHA)
    until(lambda: "guest start_screen 20000" in world.log)
    viewer.close()
    until(lambda: any(lease.over.is_set() for lease in world.machine.leases.values()))
    gate.set()
    until(lambda: len(world.machine.leases) == 1)
    assert world.supervisor.screens == set() and world.state()["users"][0]["screen"] is None


def test_a_command_that_needs_the_screen_brings_it_back(world):
    lease = _granted(world.run(screen=True))["lease"]
    assert world.ask("end_screen", user=ALPHA).next() == {"ok": True, "ended": True}
    assert world.ask("end_screen", user=ALPHA).next() == {"ok": True, "ended": False}
    assert world.call("true", lease=lease, screen=True).rest()[-1]["exit"]["code"] == 0
    assert world.log.count("guest start_screen 20000") == 2


def test_a_screen_that_ended_by_itself_is_opened_anew_for_the_next_command(world):
    lease = _granted(world.run(screen=True))["lease"]
    viewer = world.viewer()
    token = _granted(viewer)["token"]
    world.supervisor.screens.clear()
    assert world.call("true", lease=lease, screen=True).rest()[-1]["exit"]["code"] == 0
    ended = viewer.next()
    assert ended is not None and ended["why"] == "screen_ended"
    assert world.state()["users"][0]["screen"]["token"] != token, "an old name opens nothing"
    world.supervisor.screens.clear()
    world.supervisor.refuse["start_screen"] = "the session ended"
    assert "session ended" in _refused(world.call("true", lease=lease, screen=True))["message"]
    assert world.state()["users"][0]["screen"] is None


def test_ending_a_screen_ends_its_viewers_and_nobody_else(world):
    run, viewer = world.run(screen=True), world.viewer()
    _granted(run)
    _granted(viewer)
    assert world.ask("end_screen", user=ALPHA).next() == {"ok": True, "ended": True}
    ended = viewer.next()
    assert ended is not None and ended["why"] == "screen_ended"
    until(lambda: len(world.machine.leases) == 1)
    assert world.machine.state == "running" and "guest end_user 20000" not in world.log


# ---- what a lease waits for -------------------------------------------------------------------


def test_nothing_runs_while_the_operators_settings_cannot_be_read(world):
    world.settings(network=None)
    error = _refused(world.run())
    assert error["code"] == "refused" and "machine_network" in error["message"]
    assert world.machine.state == "off" and world.helper.rules[-1] == ("closed", [])
    (world.env.control / "settings.json").unlink()
    assert "has not written it" in _refused(world.run())["message"]
    assert "has not written it" in world.state()["settings_error"]


def test_a_caller_hears_that_it_still_waits_until_its_answer_and_never_after(world, monkeypatch):
    """The engine takes a broker that is silent for `lease._SILENCE_S` for gone, and gives up."""
    assert server.WAITING_EVERY_S * 3 < lease._SILENCE_S
    monkeypatch.setattr(server, "WAITING_EVERY_S", 0.02)
    synced = threading.Event()
    monkeypatch.setattr(world.broker.engine_env, "_sync", lambda *_: synced.wait(10))
    for ask in (world.run, lambda: world.call("sleep 0.2; echo done")):
        synced.clear()
        (world.env.checkout / "uv.lock").write_text(f"lock {ask}")
        until(lambda: not world.machine.leases)
        caller = ask()
        assert [set(caller.wire.recv()) for _ in range(5)] == [{"waiting"}] * 5
        synced.set()
        assert "error" not in (caller.next() or {"error": "none"})
        time.sleep(0.1)
        world.machine.power_off()
        while (message := caller.wire.recv()) is not None:
            assert "waiting" not in message


def test_the_engines_packages_follow_the_lock_file_but_not_under_somebody(world):
    lease = _granted(world.run())["lease"]
    assert world.synced == ["sync"]
    _granted(world.run(BETA))
    assert world.synced == ["sync"]
    (world.env.checkout / "uv.lock").write_text("lock 2")
    assert _refused(world.run(BETA))["code"] == "busy"
    under = world.call("true", lease=lease)
    assert under.rest()[-1] == {"exit": {"code": 0, "signal": None}}, "the run goes on as it began"
    for caller in world.callers:
        caller.close()
    until(lambda: not world.machine.leases)
    _granted(world.run())
    assert world.synced == ["sync", "sync"]
