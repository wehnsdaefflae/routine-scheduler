"""The console's pause click over a pause a drain holds, and what the console is told of it."""

from __future__ import annotations

from rsched.scheduling import pause


def test_the_operators_click_makes_a_drains_pause_his(api_client):
    """The runs marked with the pause cycle stay held, so taking the pause over keeps the cycle."""
    client, _ = api_client
    server = client.app.state.server
    held = pause.hold(server, "gateway")
    assert client.get("/api/status").json()["paused_by"] == ["gateway"]
    assert client.post("/api/settings/pause").status_code == 200
    assert client.get("/api/status").json()["paused_by"] == ["operator"]
    assert not pause.lifted_since(server, held.cycle)
    assert not pause.release(server, "gateway") and pause.paused(server)


def test_the_operators_resume_ends_a_drains_pause(api_client):
    client, _ = api_client
    server = client.app.state.server
    held = pause.hold(server, "gateway")
    assert client.delete("/api/settings/pause").status_code == 200
    assert pause.lifted_since(server, held.cycle) and pause.holders(server) == []
