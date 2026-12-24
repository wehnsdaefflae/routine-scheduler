"""At the cap, the arming count is reconciled against the run's own transcript, so a charge
nothing gave back cannot retire an approval (D343): two approved recipe-revision cards stood
permanently unclickable because one provider outage spent all three attempts on each in seconds,
every leg ending with its model chain exhausted before a single call, and the refund that now
covers that (F1053) is forward-only with no ending left to run for a leg already over — while the
transcript records either way which legs reached the work, an acting leg leaving an
`assistant_action` before its `revise_leg` finish and a dead-chain leg leaving none.
"""

from __future__ import annotations

import pytest

from helpers import server_for
from rsched.core.paths import atomic_write_json, read_json
from rsched.endpoints.base import EndpointError
from rsched.engine.finish import recipeproposal
from rsched.engine.loop.runtime import run_routine
from rsched.messages import pending
from rsched.messages.inbox import file_message
from rsched.runs import revisearm, transcript
from rsched.runs.revise import NARROW, write_revise_marker
from run_builders import mk_run
from scripted_endpoint import finish

TS = "20261106-090000"


def _queued(srv, slug: str, ts: str, lines: list[str]) -> dict:
    return pending.queue(srv, kind=recipeproposal.KIND, routine=slug, run_id=f"{slug}:{ts}",
                         fields={"lines": lines, "run_id": f"{slug}:{ts}"},
                         summary="proposes a revision to its own recipe")


def _arm_leg(routine_dir, run_dir, card: dict, lines: list[str]) -> None:
    text = "The operator approved: " + "; ".join(lines)
    revisearm.arm(run_dir, proposal=card["id"], lines=lines)
    write_revise_marker(run_dir, text, leg=NARROW)
    file_message(routine_dir, text, via="web-converse")


def _charge(run_dir, arms: int) -> None:
    """The count a pre-F1053 outage left on the record, with its lines intact — the state both
    of his cards were actually in."""
    rec = revisearm.armed(run_dir)
    atomic_write_json(revisearm.record_path(run_dir), {**rec, "arms": arms})


def test_a_count_no_ending_gave_back_is_corrected_from_the_transcript(make_routine, scripted):
    """The D343 state exactly — three legs that never reached a model call and a count of three
    that no `settle` will ever refund because every one of those legs is over — so the cap reads
    what the transcript says before it refuses, and the approval is clickable again without
    anyone editing a run record by hand."""
    d = make_routine(slug="outage")
    server = server_for(d)
    scripted([{"say": "Doing the task.", "kind": "write_file", "path": "state/p.txt",
               "content": "p"}, finish(summary="task done")])
    _status, run_dir = run_routine(d, server, run_ts=TS)
    card = _queued(server, "outage", TS, ["main.md — drop step 4"])

    for _ in range(revisearm.MAX_ARMS):
        _arm_leg(d, run_dir, card, ["main.md — drop step 4"])
        scripted([EndpointError("otari 502 Bad Gateway; chain exhausted")])
        run_routine(d, server, run_ts=TS, resume_from=TS)
    _charge(run_dir, revisearm.MAX_ARMS)

    assert revisearm.legs_that_reached_the_work(run_dir) == 0
    assert revisearm.arm_blocker(run_dir) == ""
    assert revisearm.arms_spent(run_dir) == 0
    # the correction is WRITTEN, so the record on disk stops contradicting the transcript
    assert read_json(revisearm.record_path(run_dir))["arms"] == 0
    # and his wording survives it — the record is the only place an armed leg's lines are held
    assert revisearm.approved_lines(run_dir) == ["main.md — drop step 4"]
    assert [row["id"] for row in pending.load_all(server.routines_home)] == [card["id"]]


def test_legs_that_reached_the_work_still_retire_the_card(make_routine, scripted):
    """The cap's own job, unchanged: these legs read the recipe and left the edit unmade, so the
    transcript CONFIRMS all three charges and the refusal stands — the reconciliation can only
    ever lower a count to what the record of events supports."""
    d = make_routine(slug="atwork")
    server = server_for(d)
    scripted([{"say": "Doing the task.", "kind": "write_file", "path": "state/p.txt",
               "content": "p"}, finish(summary="task done")])
    _status, run_dir = run_routine(d, server, run_ts=TS)
    card = _queued(server, "atwork", TS, ["main.md — drop step 4"])

    for _ in range(revisearm.MAX_ARMS):
        _arm_leg(d, run_dir, card, ["main.md — drop step 4"])
        scripted([{"say": "Reading it first.", "kind": "read_file", "path": "main.md"},
                  EndpointError("otari 502 Bad Gateway; chain exhausted")])
        run_routine(d, server, run_ts=TS, resume_from=TS)

    assert revisearm.legs_that_reached_the_work(run_dir) == revisearm.MAX_ARMS
    assert str(revisearm.MAX_ARMS) in revisearm.arm_blocker(run_dir)
    assert revisearm.arms_spent(run_dir) == revisearm.MAX_ARMS


def test_an_unreadable_transcript_leaves_the_cap_refusing(make_routine):
    """Fail CLOSED, because the cap is a safety rail — a card whose legs keep dying at the work
    must stop being offered — so a run whose transcript is gone (retention, a lost volume) keeps
    its charge rather than being handed three fresh attempts by the absence of evidence."""
    d = make_routine(slug="noproof")
    run_dir = mk_run(d, TS, "finished")
    revisearm.arm(run_dir, proposal="pc-x", lines=["main.md — x"])
    _charge(run_dir, revisearm.MAX_ARMS)

    assert revisearm.legs_that_reached_the_work(run_dir) is None
    assert str(revisearm.MAX_ARMS) in revisearm.arm_blocker(run_dir)
    assert revisearm.arms_spent(run_dir) == revisearm.MAX_ARMS


def test_a_card_below_the_cap_never_reads_the_transcript(make_routine, monkeypatch):
    """The blocker is asked on every render of the Decisions page, once per revision card, and
    F1049 is this repository's standing lesson about seconds found on a request path: streaming a
    transcript to answer a question the integer already answers is a cost no ordinary read may
    pay, so only the cap — where a wrong count costs the operator an approval — reads it."""
    d = make_routine(slug="cheap")
    run_dir = mk_run(d, TS, "finished")
    revisearm.arm(run_dir, proposal="pc-y", lines=["main.md — y"])
    _charge(run_dir, revisearm.MAX_ARMS - 1)
    # A transcript that EXISTS, so nothing but the cap test itself can stop the read: without
    # one the reader returns at its existence check and this guard proves nothing (measured —
    # it stayed green through a neuter that reconciled on every call).
    (run_dir / "transcript.jsonl").write_text(
        '{"type": "finish", "payload": {"revise_leg": {"status": "ok"}}}\n', encoding="utf-8")

    def refuse(_path):
        raise AssertionError("the transcript was read below the cap")

    monkeypatch.setattr(transcript, "stream_events", refuse)
    assert revisearm.arm_blocker(run_dir) == ""


@pytest.mark.parametrize("arms", [1, 2])
def test_a_count_the_transcript_cannot_lower_is_left_alone(make_routine, arms):
    """It corrects a count DOWN to what happened and never up: a record below the cap is not
    rewritten at all, so nothing here can charge an approval for a leg that never ran."""
    d = make_routine(slug=f"keep{arms}")
    run_dir = mk_run(d, TS, "finished")
    revisearm.arm(run_dir, proposal="pc-z", lines=["main.md — z"])
    _charge(run_dir, arms)

    assert revisearm.arm_blocker(run_dir) == ""
    assert revisearm.arms_spent(run_dir) == arms
