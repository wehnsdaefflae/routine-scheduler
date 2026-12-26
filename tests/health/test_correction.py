"""`run_corrected` (`health.correction`): a run resumed and finished `ok` files one row naming the
endings it supersedes. Nothing is erased; each reader resolves the earlier rows by stamp, and only
a row that claims the run did not finish can be superseded."""

import asyncio

import pytest

from health_rows import write_health
from held_clock import ago, hold_clock
from helpers import health_events, server_for, tmp_server
from rsched.daemon.lane_chains import LaneRunManager
from rsched.engine.loop.runtime import run_routine
from rsched.fleet import lane_runs, lanes
from rsched.health import correction, stream
from rsched.health.reads import blocked_fleet, budget_endings
from rsched.health.vocab import BLOCKED_EVENTS, REPEAT_COOLDOWN_HOURS
from rsched.readmodels.health.wrong_turns import fold as wrong_turn_fold
from rsched.runs import registry
from run_builders import FakeRunner, mk_run
from scripted_endpoint import finish, write_file

TS = "20260708-070000"
RUN = "alpha:r1"


def _corrected(hours, *superseded, run_id=RUN):
    return {"event": "run_corrected", "routine": "alpha", "run_id": run_id, "ts": ago(hours),
            "superseded": list(superseded), "detail": "resumed to ok"}


def _wrong_turn(hours, reason, *, routine="alpha", detail=""):
    return {"event": "wrong_turn_detected", "routine": routine, "run_id": f"{routine}:r1",
            "ts": ago(hours), "reason": reason, "turn": 7, "detail": detail}


@pytest.fixture
def server(tmp_path, monkeypatch):
    hold_clock(monkeypatch, stream)
    return tmp_server(tmp_path, create=False)


# ---- the writer: a run that ended ok -----------------------------------------------------------


@pytest.mark.parametrize(("first_leg", "status", "ending", "budgets"), [
    (["nope one", "nope two", "nope three"], "failed", "run_failed", {}),
    ([*[write_file(f"state/p{i}.txt", say=f"Step {i}.") for i in range(3)],
      finish("partial", "out of turns, resume here")], "partial", "budget_exhausted",
     {"max_turns": 3}),
])
def test_a_resumed_run_that_finishes_ok_supersedes_its_own_ending(
        make_routine, scripted, first_leg, status, ending, budgets):
    """The ending stays on the record, since it happened; the row beside it says the run did not,
    in the end, stop there. A further ok leg has nothing left to correct."""
    d = make_routine(slug="alpha", budgets=budgets)
    scripted(first_leg)
    assert run_routine(d, server_for(d), run_ts=TS)[0] == status
    for summary in ("the rest is done", "and a follow-up"):
        scripted([write_file("state/more.txt", summary), finish("ok", summary)])
        assert run_routine(d, server_for(d), run_ts=TS, resume_from=TS)[0] == "ok"
    assert len(health_events(d.parent, event=ending)) == 1
    [row] = health_events(d.parent, event="run_corrected")
    assert (row["routine"], row["run_id"]) == ("alpha", f"alpha:{TS}")
    assert ending in row["superseded"]
    assert "the rest is done" in row["detail"]


def test_a_resumed_run_that_ends_partial_corrects_nothing(make_routine, scripted):
    d = make_routine(slug="alpha")
    scripted(["nope one", "nope two", "nope three"])
    assert run_routine(d, server_for(d), run_ts=TS)[0] == "failed"
    scripted([finish("partial", "still blocked on the same source")])
    assert run_routine(d, server_for(d), run_ts=TS, resume_from=TS)[0] == "partial"
    assert health_events(d.parent, event="run_corrected") == []


def test_a_run_that_was_ok_from_the_start_files_no_correction(make_routine, scripted):
    d = make_routine(slug="alpha")
    scripted([write_file("state/a.txt", say="One step."), finish("ok", "done")])
    assert run_routine(d, server_for(d), run_ts=TS)[0] == "ok"
    assert health_events(d.parent, event="run_corrected") == []


def test_a_second_correction_names_only_what_the_first_did_not(tmp_path):
    rows = [{"event": "run_failed", "routine": "alpha", "run_id": RUN, "ts": ago(9)},
            _corrected(8, "run_failed"),
            {"event": "budget_exhausted", "routine": "alpha", "run_id": RUN, "ts": ago(3),
             "status": "partial", "resource": "turns"}]
    write_health(tmp_path, rows)
    correction.record(tmp_path, routine="alpha", run_id=RUN)
    newest = health_events(tmp_path, event="run_corrected")[-1]
    assert newest["superseded"] == ["budget_exhausted"]
    assert "budget_exhausted (turns)" in newest["detail"]


def test_a_correction_is_always_written_and_is_no_blocked_work():
    """A suppressed correction leaves the original ending standing on every surface that resolves
    it, and a corrected run did the work it owed."""
    assert correction.EVENT not in REPEAT_COOLDOWN_HOURS
    assert correction.EVENT not in BLOCKED_EVENTS


# ---- the readers -------------------------------------------------------------------------------


def test_only_the_turn_that_ended_the_run_is_folded_away(server):
    """A turn that exhausted its attempts lost the run, until the run was resumed to ok; a turn
    merely rejected was paid for and produced nothing, which no resume gives back."""
    write_health(server.routines_home, [
        _wrong_turn(5, "attempts_exhausted", detail="it ended the run"),
        _wrong_turn(4, "schema_rejected", detail="no such field"),
        _wrong_turn(3, "attempts_exhausted", routine="beta", detail="another ending"),
        _corrected(1, "wrong_turn_detected")])
    rows = wrong_turn_fold(server)["rows"]
    assert {(r["reason"], *r["routines"]) for r in rows} == {
        ("schema_rejected", "alpha"), ("attempts_exhausted", "beta")}


def test_a_run_that_fails_again_after_a_correction_is_counted_again(server):
    """The reader compares stamps, never a flag that the run was corrected once: it is failing
    now, and folding it away would hide a live problem."""
    write_health(server.routines_home, [
        _wrong_turn(6, "attempts_exhausted", detail="first ending"),
        _corrected(4, "wrong_turn_detected"),
        _wrong_turn(1, "attempts_exhausted", detail="and again")])
    out = wrong_turn_fold(server)
    assert (out["total"], out["rows"][0]["detail"]) == (1, "and again")


@pytest.mark.parametrize("event", ["finish_gate_failed", "model_chain_exhausted"])
def test_a_row_that_claims_no_ending_outlives_the_correction(server, event):
    """An ending the checks never judged is not checked by a later one that they did, and the
    provider that was down cost its turn whatever the run did next."""
    write_health(server.routines_home, [
        {"event": event, "routine": "alpha", "run_id": RUN, "ts": ago(4)},
        _corrected(1, "run_failed")])
    [row] = blocked_fleet(server)["rows"]
    assert (row["event"], row["count"], row["corrected"]) == (event, 1, False)


def test_a_corrected_leg_is_counted_apart_from_how_the_routines_runs_ended(server):
    """The count moves rather than vanishing: the budget really did end that leg. A leg the budget
    ended that was `ok` all the same claims no bad ending, so nothing takes it back."""
    ending = {"event": "budget_exhausted", "routine": "alpha", "status": "partial"}
    write_health(server.routines_home, [
        {**ending, "run_id": RUN, "ts": ago(5)}, _corrected(1, "budget_exhausted"),
        {**ending, "run_id": "alpha:r2", "ts": ago(4)},
        {**ending, "run_id": RUN, "ts": ago(4), "status": "ok"},
        {"event": "run_partial", "routine": "alpha", "run_id": "alpha:r3", "ts": ago(3)}])
    out = budget_endings(server, "alpha")
    assert (out["budget_exhausted"], out["run_partial"], out["corrected"]) == (2, 1, 1)


@pytest.mark.parametrize("corrected", [True, False])
def test_a_lane_close_stops_blaming_a_member_that_was_corrected(server, corrected):
    """The row stays either way, since the chain's remaining members did not run; what it stops
    claiming is that the member it names failed."""
    said = "morning: 2 member runs, 1 not-ok (alpha)"
    write_health(server.routines_home, [
        {"event": "lane_chain_stopped", "routine": "l-1", "run_id": "lr-9", "ts": ago(4),
         "detail": said, "stopped_by": RUN},
        *([_corrected(1, "run_failed")] if corrected else [])])
    [row] = blocked_fleet(server)["rows"]
    assert row["event"] == "lane_chain_stopped" and row["corrected"] is corrected
    assert row["detail"].startswith(said)
    assert (f"{RUN} was resumed and finished ok" in row["detail"]) is corrected


def test_a_stopped_chain_names_the_run_that_stopped_it(make_routine, tmp_path):
    """A slug is not a run: without the run id nothing could match a later correction to the row."""
    server = tmp_server(tmp_path)
    home = server.routines_home
    mk_run(make_routine(slug="alpha"), TS, "failed", outcome="failed")
    lane = lanes.create(home, name="morning", members=[{"slug": "alpha"}, {"slug": "beta"}],
                        on_failure="stop")
    rec = lane_runs.arm(home, lane, default_on_failure="stop")
    lane_runs.save(home, {**rec, "cursor": 1, "current_run": f"alpha:{TS}"})
    asyncio.run(LaneRunManager(server, FakeRunner()).tick(registry.scan(server)))
    [row] = health_events(home, event="lane_chain_stopped")
    assert (row["routine"], row["stopped_by"]) == (lane["id"], f"alpha:{TS}")
