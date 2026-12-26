"""A routine that reaches its FINISH LINE stops firing by itself. Retirement is derived from the
finish line and never written, so editing the line brings the routine back; one proposal asks the
operator to make it permanent, and a finish line described at creation is a proposal too.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import yaml

from daemon_builders import quiet_scheduler
from helpers import tmp_server
from lane_builders import lane_routine, m
from rsched.authoring.scaffold import scaffold
from rsched.daemon.lane_chains import LaneRunManager
from rsched.engine.finish import verifier
from rsched.engine.loop.runtime import run_routine
from rsched.fleet import lane_runs, lanes
from rsched.messages import pending
from rsched.runs import finishline, registry, retirement
from rsched.settings import drafts
from run_builders import FakeRunner
from scripted_endpoint import finish
from scripted_run import TS, probe, scripted_server
from seeded_library import seed_libraries

NOW = "2026-09-05T09:00:00+02:00"


def _goal_met(routine_dir, text="the application is submitted"):
    """The operator's own tick on the one outcome only they judge."""
    finishline.save(routine_dir, {"outcomes": [{"text": text, "judge": "you",
                                                "status": "met"}]}, now=NOW)


# ---- the fire table -------------------------------------------------------------------------


def test_reaching_the_finish_line_stops_the_fires_and_reopening_it_restores_them(make_routine,
                                                                                tmp_path):
    """`enabled` is the operator's switch and stays as it was."""
    d = make_routine(slug="finisher")
    sched = quiet_scheduler(tmp_server(tmp_path), FakeRunner())
    assert "finisher" in sched.next_fires
    _goal_met(d)
    sched.rescan()
    assert "finisher" not in sched.next_fires
    assert yaml.safe_load((d / "routine.yaml").read_text(encoding="utf-8"))["enabled"] is True
    finishline.reopen(d)
    sched.rescan()
    assert "finisher" in sched.next_fires


def test_a_done_when_line_never_retires_anything(make_routine, tmp_path):
    """What one run delivers is asked again of every run; only the finish line ends a routine."""
    d = make_routine(slug="perrun")
    (d / "main.md").write_text("# R\n\n## Done when\n\n- d1 — one increment landed\n",
                               encoding="utf-8")
    run = d / "runs" / "2026-09-04T09-00-00"
    run.mkdir(parents=True)
    (run / "status.json").write_text('{"accounting": ["d1 met: landed"]}', encoding="utf-8")
    sched = quiet_scheduler(tmp_server(tmp_path), FakeRunner())
    assert "perrun" in sched.next_fires


def test_the_registry_reports_retired_separately_from_disabled(make_routine, tmp_path):
    done = make_routine(slug="done")
    off = make_routine(slug="off")
    (off / "routine.yaml").write_text(
        (off / "routine.yaml").read_text().replace("enabled: true", "enabled: false"))
    _goal_met(done)
    catalog = registry.scan(tmp_server(tmp_path))
    assert catalog["done"].retired is True and catalog["done"].cfg.enabled is True
    assert catalog["off"].retired is False and catalog["off"].cfg.enabled is False


def test_a_passed_until_date_retires_the_routine_and_the_tick_queues_the_card(make_routine,
                                                                             tmp_path):
    """No run is there to ask, so the scan queues the proposal, once."""
    d = make_routine(slug="deadline")
    finishline.save(d, {"outcomes": [{"text": "submitted", "judge": "run"}],
                        "until": "2026-01-31"}, now=NOW)
    server = tmp_server(tmp_path)
    sched = quiet_scheduler(server, FakeRunner())
    assert "deadline" not in sched.next_fires
    queued = pending.load_all(server.routines_home)
    assert [(q["kind"], q["routine"]) for q in queued] == [("goal-reached", "deadline")]
    assert queued[0]["fields"]["why"] == "its end date 2026-01-31 has passed"
    sched.rescan()
    assert len(pending.load_all(server.routines_home)) == 1


def test_a_date_outcome_whose_day_has_come_is_reached(make_routine, tmp_path):
    d = make_routine(slug="closes")
    finishline.save(d, {"outcomes": [{"text": "the call closes", "judge": "date",
                                      "date": "2026-02-01"}]}, now=NOW)
    assert registry.scan(tmp_server(tmp_path))["closes"].retired is True


def test_a_date_that_names_no_day_cannot_take_the_catalog_down(make_routine, tmp_path):
    """The value has the shape of a date. Raised on, it would stop the listing every page and the
    scheduler's tick read, for every routine at once."""
    make_routine(slug="healthy")
    d = make_routine(slug="baddate")
    finishline.path(d).parent.mkdir(parents=True, exist_ok=True)
    finishline.path(d).write_text(
        '{"outcomes": [{"id": "g1", "text": "closes", "judge": "date", "date": "2026-02-30"}],'
        ' "until": "2026-02-31"}', encoding="utf-8")
    catalog = registry.scan(tmp_server(tmp_path))
    assert catalog["baddate"].retired is False and catalog["healthy"].retired is False


def test_a_future_until_leaves_the_routine_running(make_routine, tmp_path):
    d = make_routine(slug="later")
    finishline.save(d, {"outcomes": [], "until": "2999-01-01"}, now=NOW)
    sched = quiet_scheduler(tmp_server(tmp_path), FakeRunner())
    assert "later" in sched.next_fires


async def test_a_retired_lane_member_is_a_skip_and_not_a_failure(tmp_path):
    """Counted as a failure, a retirement would stop every later member of the lane every day."""
    server = tmp_server(tmp_path)
    first = lane_routine(server, "first")
    lane_routine(server, "second")
    _goal_met(first)
    lane = lanes.create(server.routines_home, name="lane", members=[m("first"), m("second")])
    lane_runs.arm(server.routines_home, lane, default_on_failure="stop")
    runner = FakeRunner()
    manager, catalog = LaneRunManager(server, runner), registry.scan(server)
    await manager.tick(catalog)
    await manager.tick(catalog)
    row = lane_runs.read(server.routines_home, lane["id"])["log"][0]
    assert (row["slug"], row["outcome"]) == ("first", "skipped")
    assert runner.fired == [("second", "lane")]


# ---- a run proves it: the proposal and the two decisions that settle it ----------------------


def test_the_finish_that_proves_the_last_outcome_files_one_proposal(make_routine, scripted,
                                                                   monkeypatch):
    d = make_routine(slug="goalrun")
    server = scripted_server(d)
    # the judge's own call is not what is under test
    monkeypatch.setattr(verifier, "refuted", lambda loop, claims, summary: [])
    finishline.save(d, {"outcomes": [{"text": "the report is published", "judge": "run"}]},
                    now=NOW)
    scripted([probe(), {**finish(summary="Published and verified."),
                        "accounting": ["g1 met: published and the page reads back"]}])
    status, _run_dir = run_routine(d, server, run_ts=TS)
    assert status == "ok"

    row = finishline.load(d)["outcomes"][0]
    assert row["status"] == "met" and row["evidence"] == "published and the page reads back"
    queued = pending.load_all(server.routines_home)
    assert [r["kind"] for r in queued] == ["goal-reached"]
    assert queued[0]["routine"] == "goalrun"
    assert queued[0]["fields"]["outcomes"][0]["id"] == "g1"
    assert "reached its finish line" in queued[0]["summary"]


def test_a_distance_does_not_retire_and_is_kept_for_the_next_run(make_routine, scripted,
                                                                 monkeypatch):
    d = make_routine(slug="notyet")
    server = scripted_server(d)
    monkeypatch.setattr(verifier, "refuted", lambda loop, claims, summary: [])
    finishline.save(d, {"outcomes": [{"text": "Mark signs it off", "judge": "you"}]}, now=NOW)
    scripted([probe(), {**finish(summary="Drafted."),
                        "accounting": ["g1 distance: the budget table is still open"]}])
    status, _run_dir = run_routine(d, server, run_ts=TS)
    assert status == "ok"
    row = finishline.load(d)["outcomes"][0]
    assert row["status"] == "open" and row["distance"] == "the budget table is still open"
    assert pending.load_all(server.routines_home) == []


def test_only_one_proposal_however_many_runs_follow(make_routine, tmp_path):
    """A reached finish line stays reached, so every later run would file one more."""
    d = make_routine(slug="once")
    server = tmp_server(tmp_path)
    _goal_met(d)
    ctx = SimpleNamespace(depth=0, server=server, routine=SimpleNamespace(
        dir=d, slug="once", name="Once"), run_id="once:1",
        transcript=SimpleNamespace(event=lambda *a, **k: None))
    assert retirement.maybe_propose_retirement(ctx) != ""
    assert retirement.maybe_propose_retirement(ctx) == ""
    assert len(pending.load_all(server.routines_home)) == 1


def test_approving_writes_enabled_false_through_the_one_config_writer(api_client, make_routine):
    c, _tmp = api_client
    d = make_routine(slug="retire-me")
    _goal_met(d)
    rec = pending.queue(c.app.state.server, kind="goal-reached", routine="retire-me",
                        run_id="retire-me:1", fields={"outcomes": []},
                        summary="finish line reached")

    r = c.post(f"/api/pending-creations/{rec['id']}/materialize")
    assert r.status_code == 200, r.text
    assert r.json()["retired"] == "retire-me"
    # retirement goes through the one config writer, onto the one off switch the firing path
    # reads — no second spelling beside it in the schedule
    raw = yaml.safe_load((d / "routine.yaml").read_text(encoding="utf-8"))
    assert raw["enabled"] is False
    assert "disabled" not in raw["schedule"]
    assert pending.load_all(d.parent) == []


def test_declining_reopens_the_finish_line_so_the_routine_runs_again(api_client, make_routine):
    """Discarding a retirement means "not yet". Dropping the record alone would leave the routine
    unscheduled with nothing on the page left to act on."""
    c, _tmp = api_client
    d = make_routine(slug="not-yet")
    finishline.save(d, {"outcomes": [{"text": "published", "judge": "run"}]}, now=NOW)
    finishline.record(d, {"g1": ("met", "the page reads back")}, run_id="not-yet:1", now=NOW)
    assert finishline.goal_reached(d) is True
    rec = pending.queue(c.app.state.server, kind="goal-reached", routine="not-yet",
                        run_id="not-yet:1", fields={"outcomes": []},
                        summary="finish line reached")

    r = c.post(f"/api/pending-creations/{rec['id']}/discard", json={"reason": "not really"})
    assert r.status_code == 200, r.text
    assert r.json()["reopened"] == ["g1"]
    assert finishline.goal_reached(d) is False
    # the evidence the run recorded survives being overruled
    assert finishline.load(d)["outcomes"][0]["evidence"] == "the page reads back"


def test_a_card_the_calendar_raised_cannot_be_declined(api_client, make_routine):
    """Reopening changes nothing a date decides, so the next scan would queue the card again. The
    date is changed instead, and that save withdraws the card."""
    c, tmp = api_client
    d = make_routine(slug="dated")
    c.put("/api/routines/dated/finish-line", json={"outcomes": [], "until": "2026-01-31"})
    queued = pending.load_all(tmp / "routines")
    assert [q["routine"] for q in queued] == ["dated"]

    r = c.post(f"/api/pending-creations/{queued[0]['id']}/discard", json={"reason": ""})
    assert r.status_code == 409 and "reached by the calendar" in r.json()["detail"]
    assert len(pending.load_all(tmp / "routines")) == 1

    c.put("/api/routines/dated/finish-line", json={"outcomes": [], "until": "2999-01-31"})
    assert pending.load_all(tmp / "routines") == []
    assert finishline.goal_reached(d) is False


# ---- creation -------------------------------------------------------------------------------


@pytest.fixture
def library_server(tmp_path):
    server = tmp_server(tmp_path, libraries_home=tmp_path / "lib")
    seed_libraries(server.libraries_home)
    return server


def test_the_finish_line_described_at_creation_is_proposed_not_applied(library_server):
    """It waits with everything else specific to this routine until the person accepts it."""
    server = library_server
    d = scaffold(server, slug="applier", name="Applier",
                 instruction="Prepare and submit the grant application.",
                 workflow_slug="general-task",
                 finish_line=["run: the application is submitted", "until 2026-12-31"])
    assert finishline.load(d) == {"outcomes": [], "until": ""}
    draft = drafts.read(server.routines_home, "applier")
    assert draft is not None and draft["message"] == "check the changes i recommend."
    proposed = draft["changes"]["finish_line"]["value"]
    assert proposed["until"] == "2026-12-31"
    assert [(o["judge"], o["text"]) for o in proposed["outcomes"]] == [
        ("run", "the application is submitted")]
    assert finishline.goal_reached(d) is False


def test_a_routine_created_without_a_finish_line_runs_until_switched_off(library_server):
    server = library_server
    d = scaffold(server, slug="watcher", name="Watcher", instruction="Watch the feed.",
                 workflow_slug="general-task")
    assert finishline.load(d) == {"outcomes": [], "until": ""}
    draft = drafts.read(server.routines_home, "watcher") or {"changes": {}}
    assert "finish_line" not in draft["changes"]
    assert finishline.goal_reached(d) is False
