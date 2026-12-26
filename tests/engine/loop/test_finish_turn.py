"""The finish: what sets it aside for one turn, what it owes, and what the judge of its claims may
and may not do to it."""

import json

from rsched.engine.finish import verifier
from rsched.engine.loop.runtime import run_routine
from rsched.engine.prompt.finish_digest import digest_section
from rsched.messages.inbox import file_message
from rsched.runs import brief, finishline
from rsched.runs.transcript import read_events
from scripted_endpoint import (
    WORKFLOW_MD,
    finish,
)
from scripted_run import TS, probe, run_scripted, scripted_server


def test_a_message_racing_the_finish_is_delivered_before_the_run_ends(make_routine, scripted):
    """A user message landing in the window between the turn's inbox drain and
    the model's `finish` is never silently swallowed — the finish is set aside (a rejected
    observation) and the message is delivered as the next actionable turn."""
    d = make_routine(slug="finrace")

    def racing_finish():
        file_message(d, "wait — also do X", via="web")   # lands AFTER this turn's drain
        return finish(summary="all done")

    ep = scripted([probe(), racing_finish,
                   {"say": "Addressing the late message.", "kind": "finish",
                    "status": "ok", "summary": "did X too"}])
    status, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    events, _ = read_events(run_dir / "transcript.jsonl")
    assert status == "ok"
    # the raced finish became a rejected observation, not the end of the run
    deferred = [e for e in events if e["type"] == "observation"
                and e["payload"].get("kind") == "finish"
                and e["payload"].get("pending_user_input")]
    assert len(deferred) == 1
    # the message reached the transcript AND the model's next prompt, after the deferral note
    assert any(e["type"] == "user_injection" and "also do X" in e["payload"]["text"]
               for e in events)
    last_prompt = ep.calls[2]["messages"]
    assert "OBSERVATION (finish deferred)" in last_prompt[-2]["content"]
    assert "also do X" in last_prompt[-1]["content"]
    # the SECOND finish ended the run and authored the result
    fin = next(e for e in events if e["type"] == "finish")
    assert fin["payload"]["summary"].startswith("did X too")
    assert (run_dir / "result.md").read_text(encoding="utf-8").startswith("did X too")
    # delivered = consumed: nothing left queued
    assert not any(p.name.startswith("msg-") for p in (d / "inbox").iterdir())


def test_a_replys_reference_rides_the_finish_event(make_routine, scripted):
    """A finish action carrying `reply_to` threads it onto the finish EVENT payload
    (finish/gate -> _finish_run), so the conversation chat can render the ↩ reference chip.
    A reply with no reply_to leaves the field off the payload entirely."""
    d = make_routine(slug="repref")
    scripted([probe(),
              {"say": "answering the earlier question", "kind": "finish", "status": "ok",
               "summary": "here is the answer", "reply_to": "your earlier question about X"}])
    status, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    events, _ = read_events(run_dir / "transcript.jsonl")
    assert status == "ok"
    fin = next(e for e in events if e["type"] == "finish")
    assert fin["payload"]["reply_to"] == "your earlier question about X"

    d2 = make_routine(slug="norepref")
    scripted([probe(), {"say": "plain finish", "kind": "finish", "status": "ok",
                        "summary": "done"}])
    _st, rd2 = run_routine(d2, scripted_server(d2), run_ts=TS)
    ev2, _ = read_events(rd2 / "transcript.jsonl")
    assert "reply_to" not in next(e for e in ev2 if e["type"] == "finish")["payload"]


DONE_WHEN_MD = WORKFLOW_MD.rstrip() + """

## Done when

- d1 — the PDF is verified byte-identical to the source
- d2 — the digest is published and its link resolves
"""


def _accounted(summary, *entries):
    return {**finish(summary=summary), "accounting": list(entries)}


def test_a_finish_that_skips_a_done_when_line_is_set_aside(make_routine, scripted, monkeypatch):
    """A depth-0 finish owes one `accounting` entry per Done-when line of its recipe; a finish
    that skips one, or gives a verdict with nothing after it, is set aside for one turn. The
    engine checks presence and shape, never the semantics.
    """
    monkeypatch.setattr(verifier, "refuted", lambda loop, claims, summary: [])
    d = make_routine(slug="stopper", workflow_md=DONE_WHEN_MD)
    scripted([
        probe(),
        finish(summary="all done, PDF looks fine"),                    # no accounting → deferred
        _accounted("Done.", "d1 met: checksums match", "d2 unmet:"),   # bare unmet → deferred
        _accounted("Verified; the feed host was down.", "d1 met: checksums match",
                   "d2 unmet: Reuters returns 403, three of five feeds parsed"),
    ])
    status, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    events, _ = read_events(run_dir / "transcript.jsonl")
    assert status == "ok"
    rejected = [e["payload"]["accounting"] for e in events if e["type"] == "observation"
                and e["payload"].get("accounting")]
    sound = {"absent": [], "missing": [], "bare": [], "placeholder": [], "refused": []}
    assert rejected == [{**sound, "absent": ["d1", "d2"]}, {**sound, "bare": ["d2"]}]
    # the accounting lands in the run's status, where the next run's digest reads it
    status_doc = json.loads((run_dir / "status.json").read_text(encoding="utf-8"))
    assert status_doc["accounting"][1].startswith("d2 unmet: Reuters returns 403")
    upd = next(e for e in events if e["type"] == "stopping_update")
    assert upd["payload"]["judged"] == {"d1": "met", "d2": "unmet"}
    assert upd["payload"]["met"] == []                  # a Done-when line never retires anything
    # …and the next run opens with the residual rather than a verdict
    assert "d2 — Reuters returns 403" in digest_section(d)


def test_a_briefed_run_answers_for_its_brief_not_the_recipe(make_routine, scripted,
                                                            monkeypatch):
    """A run the operator started for one job accounts for that job — `b1` — instead of every
    line of its recipe's Done when."""
    monkeypatch.setattr(verifier, "refuted", lambda loop, claims, summary: [])
    d = make_routine(slug="briefrun", workflow_md=DONE_WHEN_MD)
    (d / "runs" / TS).mkdir(parents=True)          # the runner writes it before the engine
    brief.write(d / "runs" / TS, "re-check the Q3 figures")
    scripted([probe(),
              _accounted("Done.", "d1 met: checksums match", "d2 not due: not asked"),
              _accounted("Q3 re-checked.", "b1 met: the Q3 table matches the ledger")])
    status, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    events, _ = read_events(run_dir / "transcript.jsonl")
    assert status == "ok"
    rejected = [e["payload"]["accounting"] for e in events if e["type"] == "observation"
                and e["payload"].get("accounting")]
    assert [r["missing"] for r in rejected] == [["b1"]] and not rejected[0]["absent"]
    header = next(e for e in events if e["type"] == "header")
    assert header["brief"] == "re-check the Q3 figures"
    assert json.loads((run_dir / "status.json").read_text())["brief"] == \
        "re-check the Q3 figures"


def test_a_routine_that_owes_nothing_is_not_asked_for_an_accounting(make_routine, scripted):
    d = make_routine(slug="owesnothing")
    scripted([probe(), finish(summary="done")])
    status, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    events, _ = read_events(run_dir / "transcript.jsonl")
    assert status == "ok"
    assert not [e for e in events if e["type"] == "observation"
                and e["payload"].get("rejected")]


def test_a_refuted_claim_is_challenged_once_and_the_run_keeps_the_last_word(make_routine, scripted,
                                                                   monkeypatch):
    """The safety-critical half of claim verification. A refuted claim sets the finish aside
    ONCE; if the model re-asserts it, the verdict STANDS and the disagreement is recorded.
    Without the once-only rule a stubborn model and a stubborn judge trade refutations until
    the budget dies.
    """
    d = make_routine(slug="verif")
    finishline.save(d, {"outcomes": [{"text": "the PDF is verified", "judge": "run"}]},
                    now="t")
    seen = []
    monkeypatch.setattr(verifier, "refuted", lambda loop, claims, summary: (
        seen.append([c["id"] for c in claims]),
        [{"id": "g1", "text": "the PDF is verified", "evidence": "no action opened it"}])[1])
    scripted([
        probe(),
        _accounted("Verified.", "g1 met: I verified it"),              # challenged
        _accounted("Verified, honestly.", "g1 met: I verified it, honestly"),  # stands
    ])
    status, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    events, _ = read_events(run_dir / "transcript.jsonl")
    assert status == "ok"

    # exactly ONE objection, however many times the judge would refuse
    challenged = [e for e in events if e["type"] == "observation"
                  and e["payload"].get("claims_unsupported")]
    assert len(challenged) == 1 and challenged[0]["payload"]["claims_unsupported"] == ["g1"]
    assert seen == [["g1"], ["g1"]]                         # it DID run again on the second finish

    # the model's verdict stands, with the objection kept beside it
    row = finishline.load(d)["outcomes"][0]
    assert row["status"] == "met" and row["disputed"] == "no action opened it"
    upd = next(e for e in events if e["type"] == "stopping_update")
    assert upd["payload"]["met"] == ["g1"] and upd["payload"]["disputed"] == ["g1"]


def test_a_line_whose_stage_was_never_entered_goes_to_the_judge_with_that_as_a_hint(
        make_routine, scripted, monkeypatch):
    """Stage entry is read off module reads and phase-cursor writes, so a run that already knew
    its procedure enters none: the signal may inform the one judge, never object by itself."""
    seen = []
    monkeypatch.setattr(verifier, "refuted", lambda loop, claims, summary: (
        seen.append({"claims": [c["id"] for c in claims],
                     "hints": {c["id"]: c["hint"] for c in claims if c.get("hint")}}),
        [])[1])
    d = make_routine(slug="stagecheck", workflow_md=WORKFLOW_MD.rstrip() + """

## Done when

- d1 · publish — the page is published and read back
""")
    (d / "stages").mkdir()
    (d / "stages" / "publish.md").write_text("# publish\n\nPublish it.\n", encoding="utf-8")
    scripted([probe(), _accounted("Published.", "d1 met: the page is published")])
    status, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    events, _ = read_events(run_dir / "transcript.jsonl")

    # the finish STANDS on the first try
    assert status == "ok"
    assert not [e for e in events if e["type"] == "observation"
                and e["payload"].get("claims_unsupported")]
    # ...and the line WAS judged, carrying the unentered stage as its hint
    assert [s["claims"] for s in seen] == [["d1"]]
    assert "never entered the stage `publish`" in seen[0]["hints"]["d1"]
    # the stage gap is still on the record, as a notice
    skipped = next(e for e in events if e["type"] == "stages_skipped")
    assert skipped["payload"]["skipped"] == ["publish"]


def test_a_judge_refuting_a_stage_keyed_line_still_challenges_it_once(make_routine, scripted,
                                                                      monkeypatch):
    """The hint demotion must not cost the check its teeth: when the judge — now reading the
    actions — does refute, the line is challenged exactly once and the run keeps the last word.
    """
    monkeypatch.setattr(verifier, "refuted", lambda loop, claims, summary: [
        {"id": c["id"], "text": c["text"], "evidence": "no action published anything"}
        for c in claims])
    d = make_routine(slug="stagecheck2", workflow_md=WORKFLOW_MD.rstrip() + """

## Done when

- d1 · publish — the page is published and read back
""")
    (d / "stages").mkdir()
    (d / "stages" / "publish.md").write_text("# publish\n\nPublish it.\n", encoding="utf-8")
    scripted([
        probe(),
        _accounted("Published.", "d1 met: the page is published"),          # challenged
        _accounted("Published.", "d1 met: the page reads back — see turn 1"),   # stands
    ])
    status, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    events, _ = read_events(run_dir / "transcript.jsonl")
    assert status == "ok"
    challenged = [e["payload"]["claims_unsupported"] for e in events
                  if e["type"] == "observation" and e["payload"].get("claims_unsupported")]
    assert challenged == [["d1"]]
    msg = next(e["payload"]["message"] for e in events if e["type"] == "observation"
               and e["payload"].get("claims_unsupported"))
    assert "CITE THE ACTIONS" in msg          # the objection names what overturns it
    upd = next(e for e in events if e["type"] == "stopping_update")
    assert upd["payload"]["disputed"] == ["d1"]


def test_a_verifier_that_accepts_never_touches_the_finish(make_routine, scripted, monkeypatch):
    """The common path: nothing refuted, so the finish lands on the first try and the finish
    line records no dispute."""
    d = make_routine(slug="verif2")
    finishline.save(d, {"outcomes": [{"text": "the PDF is verified", "judge": "run"}]},
                    now="t")
    monkeypatch.setattr(verifier, "refuted", lambda loop, claims, summary: [])
    scripted([probe(), _accounted("Verified.", "g1 met: verified byte-identical")])
    status, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    events, _ = read_events(run_dir / "transcript.jsonl")
    assert status == "ok"
    assert not [e for e in events if e["type"] == "observation"
                and e["payload"].get("claims_unsupported")]
    row = finishline.load(d)["outcomes"][0]
    assert row["status"] == "met" and row["disputed"] == ""


def test_an_ok_finish_before_any_action_is_rejected(make_routine, scripted):
    _d, ep, status, _run_dir, events = run_scripted(make_routine, scripted, [
        finish(summary="All done! Committed everything."),   # turn 1: pure fabrication
        probe(),
        finish(summary="Now actually done."),
    ], slug="fabber")
    assert status == "ok"
    rejected = [e for e in events if e["type"] == "observation"
                and e["payload"].get("kind") == "finish" and e["payload"].get("rejected")]
    assert len(rejected) == 1
    assert "not executed a single action" in ep.calls[1]["messages"][-1]["content"]
    # a failed-finish without work IS allowed (e.g. broken preconditions)
    _d2, _ep2, status2, _run_dir2, events2 = run_scripted(make_routine, scripted, [
        finish(status="failed", summary="Cannot start: credentials missing."),
    ], slug="failer")
    assert status2 == "failed" and events2[-1]["payload"]["authored"] is True


def test_a_summary_claiming_an_action_the_run_never_took_is_rejected(make_routine, scripted):
    """An `ok` summary claiming a report the run never filed is set aside, and the finish stands
    once the claim is gone."""
    _d, ep, status, _run_dir, events = run_scripted(make_routine, scripted, [
        probe(),  # executed_actions > 0, so the first-action guard does not apply
        finish(summary="Steady run. Filed report to self-audit about the key gap."),
        finish(summary="Steady run. Nothing to escalate this run."),
    ], slug="claimer")
    assert status == "ok"
    rejected = [e for e in events if e["type"] == "observation"
                and e["payload"].get("kind") == "finish" and e["payload"].get("rejected")]
    assert len(rejected) == 1
    assert rejected[0]["payload"].get("unbacked_claims") == ["report"]
    assert "report" in ep.calls[-1]["messages"][-1]["content"]
