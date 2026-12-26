"""The lanes API: create, reorder, schedule, pause, run and delete a lane, with every key a lane
does not have refused at both doors rather than dropped and read as saved.
"""

from __future__ import annotations

import shutil

import pytest

from lane_builders import m
from rsched.core.paths import atomic_write_json
from rsched.fleet import lanes


@pytest.fixture
def api(api_client, make_routine):
    """A client over an instance with the routines `alpha` and `beta`."""
    for slug in ("alpha", "beta"):
        make_routine(slug=slug)
    return api_client[0]


def _lane(api, *slugs, name="G"):
    r = api.post("/api/lanes", json={"name": name, "members": [m(slug) for slug in slugs]})
    assert r.status_code == 200, r.text
    return r.json()["lane"]


def _patched(api, lane_id, **change):
    r = api.patch(f"/api/lanes/{lane_id}", json=change)
    assert r.status_code == 200, r.text
    return r.json()["lane"]


def test_an_empty_instance_lists_the_default_and_what_a_lane_can_hold(api):
    body = api.get("/api/lanes").json()
    assert (body["default_on_failure"], body["lanes"]) == ("stop", [])
    assert body["on_failure_vocab"] == ["stop", "continue"]
    assert {k["slug"] for k in body["known_routines"]} == {"alpha", "beta"}


def test_a_lane_is_created_reordered_and_deleted(api):
    lane = _lane(api, "beta", "alpha")
    assert lane["members"] == [m("beta"), m("alpha")]
    lane = _patched(api, lane["id"], members=[m("alpha"), m("beta")], on_failure="continue",
                    set_on_failure=True)
    assert (lane["members"], lane["on_failure"]) == ([m("alpha"), m("beta")], "continue")
    assert api.delete(f"/api/lanes/{lane['id']}").status_code == 200
    assert api.delete(f"/api/lanes/{lane['id']}").status_code == 404
    assert api.get("/api/lanes").json()["lanes"] == []


def test_the_instance_default_takes_only_a_known_policy(api):
    def put(**body):
        return api.put("/api/lanes/default", json=body).status_code
    assert put(default_on_failure="continue") == 200
    assert put(default_on_failure="explode") == 400
    assert put(default_on_failure="stop", x=1) == 422
    assert api.get("/api/lanes").json()["default_on_failure"] == "continue"


def test_only_the_members_a_caller_adds_must_exist(api, tmp_path, make_routine):
    """A routine deleted out of band stays in its lane, and an edit resubmits the members it
    keeps: validating those would refuse every edit until somebody repaired the lane."""
    ghost = make_routine(slug="ghost")
    lane = _lane(api, "alpha", "ghost")
    shutil.rmtree(ghost)
    r = api.post("/api/lanes", json={"name": "New", "members": [m("ghost")]})
    assert r.status_code == 400 and "ghost" in r.json()["detail"]
    everyone = [m("alpha"), m("ghost"), m("beta")]
    assert _patched(api, lane["id"], members=everyone)["members"] == everyone
    r = api.patch(f"/api/lanes/{lane['id']}", json={"members": [m("alpha"), m("nobody")]})
    assert r.status_code == 400 and "nobody" in r.json()["detail"]
    rest = [m("alpha"), m("beta")]
    assert _patched(api, lane["id"], members=rest)["members"] == rest


def test_a_key_a_lane_does_not_have_is_refused_at_both_doors(api):
    """A lane carries timing and nothing else. Were `config` applied, moving a routine between
    lanes would silently change what it may do."""
    lane = _lane(api, "alpha")
    for named, body in (("config", {"config": {"permissions": ["memory"]}}),
                        ("membrs", {"membrs": [m("alpha")]}),
                        ("catchup", {"catchup": "skip"}),
                        ("flags", {"members": [{"slug": "alpha", "flags": ["x"]}]})):
        assert named not in lane
        r = api.patch(f"/api/lanes/{lane['id']}", json=body)
        assert r.status_code == 422 and named in str(r.json()["detail"]), named
        assert api.post("/api/lanes", json={"name": "Second", **body}).status_code == 422, named
    assert api.get("/api/lanes").json()["lanes"][0]["members"] == [m("alpha")]
    assert len(api.get("/api/lanes").json()["lanes"]) == 1


def test_a_leftover_catchup_key_in_the_store_is_served_to_nobody(api, tmp_path):
    home = tmp_path / "routines"
    atomic_write_json(lanes.lanes_file(home),
                      {"lanes": [{"id": "lane-x", "name": "G", "catchup": "run_once"}]})
    [lane] = api.get("/api/lanes").json()["lanes"]
    assert lane["id"] == "lane-x" and "catchup" not in lane


def test_running_a_lane_arms_one_chain(api):
    lane = _lane(api, "alpha", "beta")
    r = api.post(f"/api/lanes/{lane['id']}/run")
    assert r.status_code == 200, r.text
    run = r.json()["run"]
    assert run["members"] == [m("alpha"), m("beta")] and run["on_failure"] == "stop"
    assert (run["cursor"], run["status"]) == (0, "pending")
    assert api.get("/api/lanes").json()["in_flight"][lane["id"]]["members"] == run["members"]
    assert api.post(f"/api/lanes/{lane['id']}/run").status_code == 409


def test_a_lane_with_nobody_in_it_or_no_lane_at_all_cannot_run(api):
    assert api.post(f"/api/lanes/{_lane(api)['id']}/run").status_code == 400
    assert api.post("/api/lanes/lane-nope/run").status_code == 404


def test_a_friendly_schedule_becomes_a_cron_and_reads_back(api):
    lane = _lane(api, "alpha")
    daily = {"frequency": "daily", "time": "07:30"}
    lane = _patched(api, lane["id"], schedule={"friendly": daily})
    assert lane["cron"] == "30 7 * * *" and lane["tz"]
    body = api.get("/api/lanes").json()
    assert body["lanes"][0]["schedule_friendly"] == daily and body["server_tz"]
    r = api.patch(f"/api/lanes/{lane['id']}",
                  json={"schedule": {"friendly": {"frequency": "sometimes"}}})
    assert r.status_code == 400
    assert api.get("/api/lanes").json()["lanes"][0]["cron"] == "30 7 * * *"
    lane = _patched(api, lane["id"], schedule={"friendly": {"frequency": "manual"}})
    assert (lane["cron"], lane["tz"]) == ("", "")


def test_a_lane_is_paused_and_resumed(api):
    lane = _lane(api, "alpha")
    for paused in (True, False):
        assert _patched(api, lane["id"], paused=paused)["paused"] is paused
        assert api.get("/api/lanes").json()["lanes"][0]["paused"] is paused
