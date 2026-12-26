"""The two controls over the whole instance, a restart and the scheduling pause. Each click only sets
or lifts a durable flag the scheduler reads, so each is safe to repeat; what the scheduler does
with it is `tests/daemon`'s.
"""

from __future__ import annotations

from types import SimpleNamespace

from rsched.core.paths import atomic_write_json, read_json
from rsched.scheduling import pause
from run_builders import mk_run


def test_a_restart_is_requested_and_withdrawn_through_one_sentinel(api_client):
    """The same file a deploy drops. `started` names the process, which goes on until the scheduler
    acts: the page waits for it to change."""
    client, tmp = api_client
    sentinel = tmp / "routines" / ".control" / "restart.request"
    before = client.get("/api/status").json()
    assert before["restart_requested"] is False and before["started"]
    for _ in range(2):
        assert client.post("/api/settings/restart").json() == {
            "ok": True, "active_runs": 0, "parked": 0}
        after = client.get("/api/status").json()
        assert (after["restart_requested"], after["started"]) == (True, before["started"])
        assert sentinel.exists()
    for _ in range(2):
        assert client.delete("/api/settings/restart").status_code == 200
        assert client.get("/api/status").json()["restart_requested"] is False
        assert not sentinel.exists()


def test_the_pause_is_set_and_lifted_through_one_sentinel(api_client):
    client, _ = api_client
    server = client.app.state.server
    for act, paused in ((client.post, True), (client.delete, False)):
        for _ in range(2):
            assert act("/api/settings/pause").json() == {"ok": True, "paused": paused}
            assert pause.paused(server) is paused
            assert client.get("/api/status").json()["paused"] is paused


def test_the_pause_holds_every_live_routine_run_and_no_conversation(api_client, make_routine):
    """One the runner owns, and one it does not: a run from before a restart. Lifting the pause
    keeps what the operator paused by hand."""
    client, tmp = api_client
    routine_dir = make_routine(slug="busy")
    owned = routine_dir / "runs" / "20260913-000000"
    chat = tmp / "conversations" / "chat" / "runs" / "20260913-000000"
    for run_dir in (owned, chat):
        run_dir.mkdir(parents=True)                      # neither has written a status yet
    atomic_write_json(owned / "control.json", {"pause": True, "switch_model": "kept"})
    survivor = mk_run(routine_dir, "20260912-000000", "running")
    active = client.app.state.runner.active
    active.update({("routines", "busy"): SimpleNamespace(run_dir=owned),
                   ("conversations", "chat"): SimpleNamespace(run_dir=chat)})
    try:
        client.post("/api/settings/pause")
        cycle = pause.generation(client.app.state.server)
        assert cycle and read_json(owned / "control.json") == {
            "pause": True, "switch_model": "kept", "scheduling_pause": cycle}
        assert read_json(survivor / "control.json")["scheduling_pause"] == cycle
        assert not (chat / "control.json").exists()
        client.delete("/api/settings/pause")
        assert read_json(owned / "control.json")["pause"] is True
    finally:
        active.clear()
