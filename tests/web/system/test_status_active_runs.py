"""What `/api/status` says about the runs that are live right now. The payload carried each
run's id and nothing else, so no reader could tell a run that is WORKING from one parked on a
question without a request per routine — while the console's own restart line says "a parked run
defers the drain". `tests/web/test_api.py` owns the payload's process facts and sits at its size
ceiling; these claims are here because they share one subject: the live-run maps.
"""

from __future__ import annotations

from pathlib import Path

from run_builders import mk_run
from servers import authed_client, make_test_server


def _active(client, slug: str, state: str) -> None:
    """Register one live run with the app's real runner, with `state` on disk."""
    from rsched.daemon.active_runs import ActiveRun

    home = Path(client.app.state.server.routines_home)
    run_dir = mk_run(home / slug, "20260701-070000", state)
    client.app.state.runner.active["routines", slug] = ActiveRun(
        slug=slug, run_id=f"{slug}:20260701-070000", run_ts="20260701-070000", run_dir=run_dir)


def test_status_carries_the_state_of_every_active_run(tmp_path):
    """D347's second half: the state is served beside the id, keyed identically, so a caller
    joins the two maps without parsing a key or asking a second question."""
    with authed_client(make_test_server(tmp_path)) as client:
        _active(client, "working", "running")
        _active(client, "asking", "waiting_user")
        body = client.get("/api/status").json()
        assert body["active_runs"] == {"routines/working": "working:20260701-070000",
                                       "routines/asking": "asking:20260701-070000"}
        assert body["active_run_states"] == {"routines/working": "running",
                                             "routines/asking": "waiting_user"}


def test_the_two_live_run_maps_are_always_served_even_when_nothing_is_active(tmp_path):
    """An absent key and an empty map are different answers, and a reader deciding whether to
    wait can only tell them apart if the key is always there."""
    with authed_client(make_test_server(tmp_path)) as client:
        body = client.get("/api/status").json()
        assert body["active_runs"] == {} and body["active_run_states"] == {}


def test_a_run_that_has_written_no_legible_status_is_served_as_unknown(tmp_path):
    """The daemon registers a run before its process writes anything, so the map must answer
    for it rather than omit it — a missing entry would read as "not active"."""
    from rsched.daemon.active_runs import ActiveRun

    server = make_test_server(tmp_path)
    with authed_client(server) as client:
        run_dir = Path(server.routines_home) / "fresh" / "runs" / "20260701-070000"
        run_dir.mkdir(parents=True)
        client.app.state.runner.active["routines", "fresh"] = ActiveRun(
            slug="fresh", run_id="fresh:20260701-070000", run_ts="20260701-070000",
            run_dir=run_dir)
        assert client.get("/api/status").json()["active_run_states"] == {
            "routines/fresh": "unknown"}
