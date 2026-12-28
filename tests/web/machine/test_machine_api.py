"""`/api/machine` over a real broker whose hypervisor and guest are fakes: the state in every
condition, one screen opened, watched and ended, and a power-off that announces whom it hits."""

from __future__ import annotations

import pytest
import yaml
from starlette.websockets import WebSocketDisconnect

from machine_builders import ALPHA, BETA, WAIT_S, console_world, until
from rsched.web.machine import broker, viewers
from rsched.web.screens import relay
from servers import authed_client, make_test_server

SCREEN = {"permissions": ["desktop-sessions"]}
OPEN = "/api/machine/users/routines/alpha/screen/open"
END = "/api/machine/users/routines/alpha/screen/end"


@pytest.fixture
def world(monkeypatch):
    with console_world(monkeypatch) as found:
        yield found


@pytest.fixture
def client(tmp_path, monkeypatch):
    """The console of an instance where alpha has a screen, beta runs its commands in the machine,
    a conversation has a screen, and gamma has neither."""
    monkeypatch.setattr(viewers, "UNWATCHED_S", 0.05)
    server = make_test_server(tmp_path, conversations_home=str(tmp_path / "conversations"),
                              machine_view_url="http://novnc.test:6080/vnc.html")
    for home, slug, extra in (("routines", "alpha", SCREEN), ("routines", "beta",
                              {"isolation": "vm"}), ("routines", "gamma", {}),
                              ("conversations", "chat", SCREEN)):
        folder = tmp_path / home / slug
        folder.mkdir(parents=True)
        (folder / "routine.yaml").write_text(yaml.safe_dump({"slug": slug, "name": slug, **extra}))
    with authed_client(server) as c:
        yield c


def _users(client) -> dict[str, dict]:
    return {row["user"]: row for row in client.get("/api/machine").json()["users"]}


def test_a_broker_that_does_not_answer_is_unknown_and_hides_nobody(client, monkeypatch, tmp_path):
    """An error, or an empty list, would read as a machine that nobody uses."""
    monkeypatch.setenv("MACHINE_CONTROL", str(tmp_path / "nothing"))
    seen = client.get("/api/machine")
    assert seen.status_code == 200
    now = seen.json()
    assert now["state"] == "unknown" and "cannot be reached" in now["error"]
    assert now["network"] is None and now["memory_mb"] is None
    assert [(u["user"], u["has_screen"], u["isolation"], u["screen"]) for u in now["users"]] == [
        ("routines/alpha", True, "landlock", None), ("routines/beta", False, "vm", None),
        ("conversations/chat", True, "landlock", None)]
    for act, body in ((OPEN, None), (END, None), ("/api/machine/power-off", {"affected": []})):
        refused = client.post(act, json=body)
        assert refused.status_code == 502 and "cannot be reached" in refused.json()["detail"]


def test_a_broker_that_hangs_is_unknown_too(client, monkeypatch):
    async def never(_op, **_fields):
        raise TimeoutError

    monkeypatch.setattr(broker, "connect", never)
    assert "did not answer" in client.get("/api/machine").json()["error"]


def test_the_state_says_who_needs_the_machine_and_puts_the_working_first(client, world):
    assert client.get("/api/machine").json()["state"] == "off"
    world.run(BETA, run_id="beta:1").next()
    now = client.get("/api/machine").json()
    assert (now["state"], now["error"], now["memory_mb"]) == ("running", "", 4096)
    assert [(n["kind"], n["user"], n["run_id"], n["owner"]["href"])
            for n in now["needed_by"]] == [("run", "routines/beta", "beta:1", "#/routine/beta")]
    assert [(u["user"], u["working"], u["logged_in"]) for u in now["users"]] == [
        ("routines/beta", True, True), ("routines/alpha", False, False),
        ("conversations/chat", False, False)]


def test_a_user_whose_setting_is_gone_is_listed_while_it_is_inside(client, world):
    """Its permission can be withdrawn while its run goes on, and its screen is then still there."""
    lease = world.run({"home": "routines", "slug": "gamma"}, screen=True)
    lease.next()
    assert _users(client)["routines/gamma"]["screen"]["token"]
    lease.close()
    until(lambda: "routines/gamma" not in _users(client), "its log-off")


def test_suspended_and_failed_are_told_with_their_reasons(client, world):
    lease = world.run(ALPHA)
    lease.next()
    lease.close()
    world.suspend()
    now = client.get("/api/machine").json()
    assert now["state"] == "suspended" and now["last_suspend"]
    assert "routines/alpha" in {u["user"] for u in now["users"]}

    world.hypervisor.fail.update(boot="no memory left", restore="no memory left")
    for _ in range(2):
        world.run(ALPHA).next()
    now = client.get("/api/machine").json()
    assert now["state"] == "failed" and "no memory left" in now["last_error"]
    refused = client.post(OPEN)
    assert refused.status_code == 502 and "powers it off" in refused.json()["detail"]


def test_settings_the_broker_cannot_read_are_told(client, world):
    (world.env.control / "settings.json").write_text("{")
    assert client.get("/api/machine").json()["settings_error"]
    assert client.post(OPEN).status_code == 409


def test_opening_a_screen_wakes_the_machine_until_nobody_watches(client, world, monkeypatch):
    """The page asks for the lease first and dials afterwards. While the socket is there the lease
    holds, and a moment after it has gone the machine is nobody's again."""
    dialled = []

    class Upstream:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

        async def __aiter__(self):
            yield b"RFB 003.008\n"
            await relay.asyncio.sleep(WAIT_S)

        async def send(self, _data):
            return None

    monkeypatch.setattr(relay, "_Dial", lambda url, **_k: dialled.append(url) or Upstream())
    monkeypatch.setattr(viewers, "UNWATCHED_S", 1.0)
    opened = client.post(OPEN).json()
    row = _users(client)["routines/alpha"]
    assert row["screen"]["token"] == opened["token"] and row["screen"]["in_use"]
    assert not row["working"], "a person watching is not the routine working"
    client.post("/api/machine-view/pass")
    monkeypatch.setattr(viewers, "UNWATCHED_S", 0.05)
    with client.websocket_connect(f"/machine-view/websockify?lease={opened['lease']}",
                                  subprotocols=["binary"]) as ws:
        assert ws.receive_bytes() == b"RFB 003.008\n"
        assert dialled == [f"ws://novnc.test:6080/websockify?token={opened['token']}"]
        relay.asyncio.run(relay.asyncio.sleep(1.2))
        assert world.machine.leases, "a watched screen was given back"
    until(lambda: not world.machine.leases, "the lease's end")
    until(lambda: _users(client)["routines/alpha"]["screen"] is None, "the screen's end")


def test_a_screen_nobody_connects_to_is_given_back(client, world):
    assert client.post(OPEN).status_code == 200
    until(lambda: not world.machine.leases, "the lease's end")


def test_a_lease_that_is_over_opens_no_socket(client):
    client.post("/api/machine-view/pass")
    with pytest.raises(WebSocketDisconnect) as closed, client.websocket_connect(
            f"/machine-view/websockify?lease={'a' * 32}", subprotocols=["binary"]):
        pass
    assert closed.value.code == 1008 and "open it again" in closed.value.reason


def test_the_consoles_exit_gives_every_screen_back(tmp_path, world):
    with authed_client(make_test_server(tmp_path)) as c:
        assert c.post(OPEN).status_code == 200
        assert world.machine.leases
    until(lambda: not world.machine.leases, "the lease's end")


def test_ending_a_screen_leaves_the_run_its_commands(client, world):
    world.run(ALPHA, screen=True).next()
    assert client.post(END).json() == {"ok": True, "ended": True}
    row = _users(client)["routines/alpha"]
    assert row["screen"] is None and row["logged_in"] and row["working"]
    assert client.post(END).json() == {"ok": True, "ended": False}


def test_power_off_refuses_when_somebody_it_did_not_name_is_there(client, world):
    """Between the question and the click a run may have started, and its work would end without
    anybody having been told."""
    world.run(ALPHA, run_id="a").next()
    world.run(BETA, run_id="b").next()
    refused = client.post("/api/machine/power-off", json={"affected": ["routines/alpha"]})
    assert refused.status_code == 409 and "routines/beta" in refused.json()["detail"]
    assert world.state()["state"] == "running"
    done = client.post("/api/machine/power-off",
                       json={"affected": ["routines/alpha", "routines/beta"]})
    assert done.status_code == 200, done.text
    assert client.get("/api/machine").json()["state"] == "off"


def test_a_name_that_is_no_user_never_reaches_the_broker(client):
    assert client.post("/api/machine/users/secrets/alpha/screen/end").status_code == 422
    assert client.post("/api/machine/users/routines/-x/screen/end").status_code == 400


def test_a_deleted_conversation_leaves_no_user_and_no_home_behind(client, world, tmp_path):
    """A later conversation of the same name would find the files of this one in its home."""
    user = {"home": "conversations", "slug": "chat"}
    home = world.env.state / "homes" / "conversations--chat.img"
    folder = tmp_path / "conversations" / "chat"
    run = world.run(user, screen=True)
    run.next()
    assert home.exists()
    refused = client.delete("/api/conversations/chat")
    assert refused.status_code == 409 and "close its screen" in refused.json()["detail"]
    assert folder.exists() and home.exists()

    run.close()
    until(lambda: not world.machine.leases, "the run's end")
    until(lambda: client.delete("/api/conversations/chat").status_code == 200, "the log-off")
    assert not folder.exists() and not home.exists()


def test_a_home_nobody_could_delete_is_named_and_a_host_without_a_machine_has_none(
        client, monkeypatch, tmp_path):
    control = tmp_path / "control"
    control.mkdir()
    monkeypatch.setenv("MACHINE_CONTROL", str(control))
    chat = tmp_path / "conversations" / "chat"
    copy = chat.with_name("other")
    copy.mkdir()
    (copy / "routine.yaml").write_text(yaml.safe_dump({"slug": "other", "name": "other"}))
    assert client.delete("/api/conversations/other").json() == {"ok": True, "home_kept": ""}
    (control / "key").write_text("a-key", encoding="ascii")      # a machine whose broker is down
    kept = client.delete("/api/conversations/chat").json()["home_kept"]
    assert "cannot be reached" in kept and not chat.exists()


def test_what_the_rule_blocked_is_told_with_whose_it_was(client, world):
    row = {"from": "192.168.249.2", "to": "pypi.org", "port": "", "at": world.clock.now}
    world.sessions.blocked.holds("192.168.249.2", "conversations/chat")
    world.helper.unread.append(row)
    shown = client.get("/api/machine").json()["network"]
    assert shown["blocked_error"] == "" and shown["blocked"] == [
        {"user": "conversations/chat", "to": "pypi.org", "port": "", "at": world.clock.now,
         "owner": {"kind": "conversation", "slug": "chat", "href": "#/conversations/chat"}}]
    world.helper.refuse["blocked"] = "ipset is gone"
    assert client.get("/api/machine").json()["network"]["blocked_error"] == "ipset is gone"
