"""Every turn records which model answered it, and in which role (D188)."""

from __future__ import annotations

from helpers import server_for
from loop_endpoints import CLASSIFIER_REFUSAL, FakeEndpoint, FakeRegistry, fake_loop
from rsched.engine.loop.runtime import run_routine
from rsched.engine.models.completion import next_action
from rsched.runs.transcript import read_events
from scripted_endpoint import finish, write_file

TS = "20261022-090000"


def test_every_turn_records_the_role_and_the_model_that_served_it(make_routine, scripted):
    """A reader of the transcript tells the model that was called from the role the run asked for,
    without the config beside it."""
    d = make_routine("turnmodel")
    scripted([write_file("state/probe.txt", say="grounding work"), finish()])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    assert status == "ok"
    events, _ = read_events(run_dir / "transcript.jsonl")
    turns = [e for e in events if e["type"] == "assistant_action"]
    assert len(turns) == 2
    assert [t["usage"]["model"] for t in turns] == ["scripted/test-model"] * 2
    assert [t["usage"]["role"] for t in turns] == ["main"] * 2


def test_a_turn_the_uncensored_model_served_is_recorded_under_that_role(make_routine):
    """The role is what served the turn, not the slot the turn started in: a refused turn is the
    uncensored model's."""
    main = FakeEndpoint([CLASSIFIER_REFUSAL])
    unc = FakeEndpoint([finish(summary="served by the uncensored model")])
    loop = fake_loop(make_routine, FakeRegistry(main, unc, main, main_name="d188-unc"),
                 slug="d188unc")
    action, usage = next_action(loop)
    assert action["kind"] == "finish"
    assert usage["model"] == "unc-ep/unc-model"
    assert usage["role"] == "uncensored"
