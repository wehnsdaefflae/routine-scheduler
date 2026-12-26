"""`GET /api/status`, which every open tab polls: what build this process is and whether the served
files have left it behind, whether the instance is ready, its own addresses, and the live runs.
"""

from __future__ import annotations

import pytest

from rsched import __version__
from rsched.daemon.active_runs import ActiveRun
from rsched.web.system import skew
from run_builders import mk_run
from servers import authed_client, make_test_server

TS = "20260701-070000"
BOOTED, MOVED = "fab9f46 2026-10-19", "392379e 2026-10-19"


@pytest.mark.parametrize(("disk", "skewed"), [(BOOTED, False), (MOVED, True), ("", False)])
def test_the_running_build_is_served_beside_the_one_on_disk(tmp_path, monkeypatch, disk, skewed):
    """`/static` is read live from a checkout that moves under the process, so a release puts new
    javascript in front of an old server; the console shows its reload banner off this one flag."""
    stamps = [BOOTED]
    monkeypatch.setattr(skew, "read_stamp", lambda _repo: stamps[0])
    skew.forget_disk_stamp()
    with authed_client(make_test_server(tmp_path)) as client:
        stamps[0] = disk
        body = client.get("/api/status").json()
    skew.forget_disk_stamp()
    assert (body["version"], body["build"]) == (__version__, BOOTED)
    assert (body["disk_build"], body["build_skew"]) == (disk, skewed)


@pytest.mark.parametrize("field", ["public_url", "browser_view_url", "desktop_broker_url",
                                   "desktop_view_url"])
def test_an_address_of_the_deployment_is_served_live_and_empty_when_unset(api_client, field):
    """The process cannot derive one from its own bind address, and the operator sets them at
    runtime. The console hides a surface whose address is empty, so the key is always there."""
    client, _ = api_client
    assert client.get("/api/status").json()[field] == ""
    setattr(client.app.state.server, field, "https://host.ts.net")
    assert client.get("/api/status").json()[field] == "https://host.ts.net"


def test_the_desktops_are_configured_once_both_addresses_are_set(api_client):
    client, _ = api_client
    server = client.app.state.server
    for broker, view, configured in (("http://b", "", False), ("http://b", "http://v", True),
                                     ("", "http://v", False)):
        server.desktop_broker_url, server.desktop_view_url = broker, view
        assert client.get("/api/status").json()["desktops"] is configured


def test_the_live_runs_are_served_with_their_states_under_the_same_keys(api_client):
    """A parked run and a working one differ to whoever waits for a restart. A run is registered
    before its process has written anything, so it is `unknown`, never missing."""
    client, tmp = api_client
    body = client.get("/api/status").json()
    assert (body["active_runs"], body["active_run_states"]) == ({}, {})
    states = {"working": "running", "asking": "waiting_user", "fresh": "unknown"}
    for slug, state in states.items():
        run_dir = mk_run(tmp / "routines" / slug, TS, state)
        if state == "unknown":
            (run_dir / "status.json").unlink()
        client.app.state.runner.active["routines", slug] = ActiveRun(
            slug=slug, run_id=f"{slug}:{TS}", run_ts=TS, run_dir=run_dir)
    body = client.get("/api/status").json()
    client.app.state.runner.active.clear()
    assert body["active_runs"] == {f"routines/{slug}": f"{slug}:{TS}" for slug in states}
    assert body["active_run_states"] == {f"routines/{slug}": state
                                         for slug, state in states.items()}


def test_the_meta_routines_are_listed_with_whether_they_are_on(api_client, make_routine):
    """They install disabled; the console says so on a fresh instance."""
    client, _ = api_client
    for slug, body in (("audits", {"enabled": False, "tags": ["meta", "demo"]}),
                       ("ordinary", {"tags": ["demo"]})):
        make_routine(slug=slug)
        assert client.patch(f"/api/routines/{slug}", json=body).status_code == 200
    assert client.get("/api/status").json()["meta_routines"] == [
        {"slug": "audits", "enabled": False}]


def test_the_first_run_setup_is_needed_until_it_was_completed(api_client):
    client, tmp = api_client
    assert client.get("/api/status").json()["needs_setup"] is True
    assert client.post("/api/setup/complete").json() == {"ok": True}
    assert (tmp / ".setup-complete").exists()
    assert client.get("/api/status").json()["needs_setup"] is False
