"""Starting a run from the console while the global pause is on. The pause holds what the instance
starts by itself; the operator's click is an explicit override, and a click that starts nothing
now leaves its work where a later run finds it.
"""

from __future__ import annotations

import pytest

from rsched.fleet import lane_runs, lanes
from rsched.scheduling import pause
from run_builders import mk_run

TS = "20260710-160000"


@pytest.fixture
def paused(api_client, make_routine, monkeypatch):
    """(client, the routine dir, the starts asked of the runner) on a paused instance holding a
    routine `held` with one ended run, which is the member of a lane."""
    client, _ = api_client
    routine_dir = make_routine(slug="held")
    mk_run(routine_dir, TS, "finished", transcript=[
        {"type": "assistant_action", "turn": turn, "payload": {"say": "s"}} for turn in (1, 2)])
    assert client.post("/api/settings/pause").json() == {"ok": True, "paused": True}
    started: list[str] = []

    async def fire(cfg, *, reason="schedule", brief=""):
        started.append(f"fire {reason}")
        return f"{cfg.slug}:{TS}"

    async def resume(cfg, ts, *, reason="resume"):
        started.append(f"resume {reason}")
        return f"{cfg.slug}:{ts}"

    monkeypatch.setattr(client.app.state.runner, "fire", fire)
    monkeypatch.setattr(client.app.state.runner, "resume", resume)
    return client, routine_dir, started


@pytest.mark.parametrize(("path", "body", "start"), [
    ("/api/routines/held/run", {"json": {}}, "fire manual"),
    (f"/api/runs/held:{TS}/resume-run", {}, "resume user"),
    (f"/api/runs/held:{TS}/rewind", {"json": {"turn": 1}}, "resume user"),
    (f"/api/runs/held:{TS}/converse", {"data": {"text": "go on"}}, "resume converse")])
def test_an_explicit_start_overrides_the_pause(paused, path, body, start):
    client, _, started = paused
    assert client.post(path, **body).status_code == 200
    assert started == [start]
    assert pause.paused(client.app.state.server)          # one run, not the end of the pause


def test_a_lane_run_by_hand_is_armed_under_the_pause(paused):
    client, _, started = paused
    home = client.app.state.server.routines_home
    lane = lanes.create(home, name="night", members=[{"slug": "held"}])
    assert client.post(f"/api/lanes/{lane['id']}/run").json()["run"]["armed_by"] == "ui"
    assert lane_runs.read(home, lane["id"]) is not None and started == []


def test_a_message_for_the_next_run_starts_none(paused):
    client, routine_dir, started = paused
    r = client.post(f"/api/runs/held:{TS}/inject", data={"text": "for later"})
    assert r.json()["delivery"] == "next-run"
    assert started == [] and len(list((routine_dir / "inbox").glob("msg-*.json"))) == 1
