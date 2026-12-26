"""A reply that is no valid action, and an action repeated without effect: what the model is told,
what leaves the prompt again, when the provider's grammar is lifted, and when the run is ended."""

import json

from helpers import health_events
from rsched.core.paths import read_json
from scripted_endpoint import (
    finish,
    util,
    write_file,
)
from scripted_run import probe, run_scripted


def test_a_recovered_reply_is_recorded_and_leaves_the_prompt(make_routine, scripted):
    """The rejected reply and its correction exist to elicit the turn's action. Once it lands they
    leave the live prompt, or every later turn re-reads them; the transcript's `error` and the
    counter in status.json keep the record."""
    _d, ep, status, run_dir, events = run_scripted(make_routine, scripted, [
        "utter prose, no JSON at all",
        probe(),
        finish(),
    ])
    assert status == "ok"
    [err] = [e for e in events if e["type"] == "error"]
    assert err["payload"]["where"] == "schema"
    assert "not a valid action" in ep.calls[1]["messages"][-1]["content"]
    st = read_json(run_dir / "status.json")
    assert (st["schema_retries"], st["schema_forcefails"]) == (1, 0)
    last_prompt = json.dumps(ep.calls[-1]["messages"])
    assert "utter prose" not in last_prompt and "not a valid action" not in last_prompt


def test_three_invalid_replies_to_one_turn_fail_the_run(make_routine, scripted):
    d, _ep, status, run_dir, events = run_scripted(make_routine, scripted,
                                                   ["nope", "still nope", "nope again"])
    assert status == "failed"
    assert len([e for e in events if e["type"] == "error"]) == 3
    assert events[-1]["type"] == "finish" and events[-1]["payload"]["status"] == "failed"
    st = read_json(run_dir / "status.json")
    assert st["state"] == "failed"
    assert (st["schema_retries"], st["schema_forcefails"]) == (3, 1)
    [row] = health_events(d.parent, event="run_failed")
    assert row["routine"] == d.name


def test_an_action_repeated_five_times_is_warned_then_fails_the_run(make_routine, scripted):
    same = probe(say="again")
    _d, ep, status, _run_dir, events = run_scripted(make_routine, scripted, [same, same, same, same, same])
    assert status == "failed"
    fin = events[-1]["payload"]
    assert "repeated" in fin["summary"]
    warned = [c for c in ep.calls if "ENGINE WARNING" in c["messages"][-1]["content"]]
    assert warned, "warning observation was injected before the hard stop"
    # 5 actions authored, but only 4 executed (5th hit the fail gate)
    assert len([e for e in events if e["type"] == "observation"]) == 4


def test_a_correction_shows_an_example_and_names_a_repeated_mistake(make_routine, scripted):
    """A payload-merged write_file (the file's keys at top level, no content) gets a retry message
    carrying a concrete kind example; returning the identical action again adds the do-not-repeat
    escalation."""
    bad = {"say": "writing phase", "kind": "write_file", "path": "state/phase.json",
           "status": "ok", "summary": "phase = orient", "workflow": "self-audit"}
    _d, ep, status, _run_dir, _events = run_scripted(make_routine, scripted, [
        dict(bad), dict(bad), write_file("state/phase.json", '{"phase": "orient"}'),
        finish(),
    ])
    assert status == "ok"
    first_retry = ep.calls[1]["messages"][-1]["content"]
    assert '"kind": "write_file"' in first_retry          # the concrete example
    assert "plain JSON object" in first_retry
    assert "SAME invalid action" not in first_retry       # not yet a repeat
    second_retry = ep.calls[2]["messages"][-1]["content"]
    assert "SAME invalid action" in second_retry
    assert ep.calls[2]["schema"] is None                  # final attempt: grammar dropped


def test_four_retry_burdened_turns_in_a_row_fail_the_run(make_routine, scripted):
    """Every turn landed a valid action in the end, at the price of a full-prompt retry each: a
    run limping like that is ended early, with an outcome that names the model's capability."""
    seq = []
    for n in range(4):
        # distinct targets: the REPEAT guard must never be the one that fires here
        seq += [f"nope {n}", write_file(f"state/r{n}.txt", content="x", say="recovered")]
    seq += [finish(summary="never reached")]
    _d, _ep, status, run_dir, events = run_scripted(make_routine, scripted, seq)
    assert status == "failed"
    st = read_json(run_dir / "status.json")
    assert st["schema_retries"] == 4
    fin = [e for e in events if e["type"] == "finish"][-1]
    assert "cannot reliably hold the action schema" in fin["payload"]["summary"]


def test_a_finish_that_landed_is_never_failed_for_its_retries(make_routine, scripted):
    """A finish ends the run anyway, so failing it for the retry streak would buy nothing and lose
    the authored summary."""
    seq = []
    for n in range(3):
        seq += [f"nope {n}", write_file(f"state/r{n}.txt", content="x", say="recovered")]
    seq += ["nope 3", finish("partial", "three of four files; resume at state/r3.txt")]
    _d, _ep, status, _run_dir, events = run_scripted(make_routine, scripted, seq)
    assert status == "partial"
    fin = [e for e in events if e["type"] == "finish"][-1]
    assert fin["payload"]["authored"] is True
    assert "resume at state/r3.txt" in fin["payload"]["summary"]


def test_a_clean_turn_resets_the_retry_streak(make_routine, scripted):
    """Only CONSECUTIVE retry-burdened turns end a run; four with a clean one between do not."""
    seq = []
    for n in range(3):
        seq += [f"nope {n}", write_file(f"state/r{n}.txt", content="x", say="recovered")]
    seq += [write_file("state/clean.txt", content="x", say="clean turn"),
            "nope again", write_file("state/again.txt", content="x", say="recovered"),
            finish(summary="made it")]
    _d, _ep, status, run_dir, _events = run_scripted(make_routine, scripted, seq)
    assert status == "ok"
    st = read_json(run_dir / "status.json")
    assert st["schema_retries"] == 4


def test_a_repeat_warning_lifts_the_providers_grammar_for_a_turn(make_routine, scripted):
    """Three identical valid-but-ineffective actions lift the provider-side schema for the
    next completions (grammar distortion can suppress optional fields like args while the
    model narrates that it keeps forgetting them)."""
    same = util("git-log", say="Trying git-log.")
    _d, ep, status, _run_dir, _events = run_scripted(make_routine, scripted, [
        dict(same), dict(same), dict(same),
        util("git-log", args=["--stat"], say="Now with args."),
        finish(),
    ])
    assert status == "ok"
    warned = [m for c in ep.calls for m in c["messages"]
              if m["role"] == "user" and "structured-output constraint is lifted" in m["content"]]
    assert warned                                  # the WARN nudge announced the lift
    assert ep.calls[3]["schema"] is None           # completion after WARN ran schema-free
    assert ep.calls[4]["schema"] is not None       # ...and the constraint returns after the window


def test_a_second_rescue_lifts_the_grammar_for_the_rest_of_the_run(make_routine, scripted):
    """Two repeat-streak rescues settle the diagnosis: the provider grammar stays off for
    the rest of the run instead of re-triggering the suppression cycle per util call."""
    a = util("git-log", say="A.")
    b = util("dir-tree", say="B.")
    _d, ep, status, _run_dir, events = run_scripted(make_routine, scripted, [
        dict(a), dict(a), dict(a),                       # streak 1 → shed #1
        util("git-log", args=["--stat"], say="A ok."),
        dict(b), dict(b), dict(b),                       # streak 2 → shed #2 → sticky off
        util("dir-tree", args=["./data"], say="B ok."),
        util("pytest-run", args=["/x"], say="C."),
        finish(),
    ])
    assert status == "ok"
    assert ep.calls[-1]["schema"] is None                # still off at the final completion
    note = [e for e in events if e["type"] == "error"
            and "disabled for the rest of the run" in e["payload"].get("message", "")]
    assert len(note) == 1
