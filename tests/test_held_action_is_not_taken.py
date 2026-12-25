"""A HELD or REFUSED action is not one the run TOOK — D243 (review item E4.3)."""

from __future__ import annotations

from helpers import prompt_text, reminder, seed_local_reminders, server_for, set_capabilities
from rsched.engine.loop.loop import EngineLoop
from rsched.engine.loop.runtime import run_routine
from rsched.runs.transcript import read_events
from scripted_endpoint import finish, write_file

TS = "20260906-090000"


def report(title: str, detail: str, target: str = "self-audit") -> dict:
    """A `report` action as the model emits one (conftest has no helper for this kind)."""
    return {"say": "Raising it.", "kind": "report", "title": title, "detail": detail,
            "target": target}


def _run(make_routine, scripted, replies, *, local=(), **caps):
    d = make_routine(slug="heldr")
    set_capabilities(d, reminders="local", **caps)
    if local:
        seed_local_reminders(d, list(local), {})
    ep = scripted(replies)
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    events, _ = read_events(run_dir / "transcript.jsonl")
    return d, ep, status, events


def test_a_summary_claiming_a_held_report_is_rejected(make_routine, scripted):
    """THE DEFECT. The run emits a `report` that a reminder holds — so nothing is filed — and
    then finishes `ok` claiming it. The claim guard must reject that finish; before the fix the
    held action was in `turn_records`, so `report` read as taken and the claim sailed through.
    """
    caution = "a report to that routine is read by nobody until Monday"
    _d, ep, status, events = _run(
        make_routine, scripted,
        [write_file("state/probe.txt", content="x"),      # something really executed
         report(title="the outage", detail="the key gap", target="self-audit"),
         finish(summary="Steady run. Filed report to self-audit about the key gap."),
         finish(summary="Steady run. Nothing to escalate this run.")],
        local=[reminder(rid="rem-r", regex=r"^report ", desc=caution)])

    holds = [e for e in events if e["type"] == "observation"
             and e["payload"].get("kind") == "reminder_hold"]
    assert len(holds) == 1, "the report was not held — the test proves nothing"
    assert "ACTION HELD" in prompt_text(ep)

    rejected = [e for e in events if e["type"] == "observation"
                and e["payload"].get("kind") == "finish" and e["payload"].get("rejected")]
    assert len(rejected) == 1, "a summary claiming a HELD report was accepted"
    assert rejected[0]["payload"].get("unbacked_claims") == ["report"]
    assert status == "ok"            # the second finish, without the claim, stands


def test_an_executed_report_still_backs_its_claim(make_routine, scripted):
    """The other half of the contract, which must NOT change: a report that really ran backs a
    summary that says so. Without this the fix could pass by rejecting everything.
    """
    _d, _ep, status, events = _run(
        make_routine, scripted,
        [report(title="the outage", detail="the key gap", target="self-audit"),
         finish(summary="Steady run. Filed report to self-audit about the key gap.")])

    rejected = [e for e in events if e["type"] == "observation"
                and e["payload"].get("kind") == "finish" and e["payload"].get("rejected")]
    assert rejected == [], "an executed report did not back its own claim"
    assert status == "ok"


def test_a_resumed_leg_rebuilds_the_kinds_behind_its_count(make_routine, scripted):
    """The counter and the kind set are rebuilt from the SAME predicate on resume, so an
    earlier leg's report still backs a later leg's summary.
    """
    d = make_routine(slug="resumer")
    set_capabilities(d, reminders="local")
    # The first leg files the report and ends WITHOUT claiming it, so what the resumed leg's
    # claim rests on is the rebuild and nothing else.
    scripted([report(title="the outage", detail="the key gap", target="self-audit"),
              finish(summary="Raised it; wrapping up here.")])
    run_routine(d, server_for(d), run_ts=TS)

    # the resumed leg claims the report the FIRST leg filed
    scripted([finish(summary="Filed report to self-audit about the key gap.")])
    status2, run_dir2 = run_routine(d, server_for(d), run_ts=TS, resume_from=TS)
    events2, _ = read_events(run_dir2 / "transcript.jsonl")

    rejected = [e for e in events2 if e["type"] == "observation"
                and e["payload"].get("kind") == "finish" and e["payload"].get("rejected")]
    assert rejected == [], "a resumed leg rejected a claim its first leg's report backs"
    assert status2 == "ok"


def test_the_two_attributes_their_layers_set_are_declared_on_the_loop():
    """`assist.configure` sets `assist_undo_points` and `reminders/layer.configure` sets
    `reminders`; neither was in the class's annotations, so the contract the other
    attributes keep did not cover them.
    """
    for name in ("assist_undo_points", "reminders"):
        assert name in EngineLoop.__annotations__, f"{name} is set by a layer but undeclared"
