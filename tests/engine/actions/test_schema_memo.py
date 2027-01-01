"""A rejection earned again: the correction names the repeat across turns, quotes the field it is
about, and never ends the run."""

from __future__ import annotations

from pathlib import Path

from helpers import health_events, server_for
from rsched.engine.actions.actionschema import ACTION_SCHEMA
from rsched.engine.loop import wrongturn
from rsched.engine.loop.runtime import run_routine
from rsched.runs.transcript import read_events
from scripted_endpoint import finish

TS = "20261025-090000"

#: A valid, side-effect-free action — the reply that RECOVERS a turn after its rejection.
READ = {"say": "Reading the recipe.", "kind": "read_file", "path": "main.md"}

#: An action the schema rejects with `(root): 'say' is a required property`.
NO_SAY = {"kind": "read_file", "path": "main.md"}

#: A different rejection: a util name as the kind, which the rejection answers without quoting a
#: field, since `kind` is a bare enum.
BAD_KIND = {"say": "Reading the photo library.", "kind": "immich"}


def _run_home(make_routine, scripted, replies, *, slug="memor", ts=TS):
    """One scripted run, returning (routines_home, endpoint, status, transcript events) — the
    home is where the health stream lands, for the one test that reads a filed row."""
    d = make_routine(slug=slug)
    ep = scripted(replies)
    status, run_dir = run_routine(d, server_for(d), run_ts=ts)
    events, _ = read_events(Path(run_dir) / "transcript.jsonl")
    return d.parent, ep, status, events


def _run(make_routine, scripted, replies, **kw):
    _home, ep, status, events = _run_home(make_routine, scripted, replies, **kw)
    return ep, status, events


def _accepted(events: list[dict]) -> list[str]:
    return [e["payload"]["kind"] for e in events if e["type"] == "assistant_action"]


def _corrections(ep) -> list[str]:
    """Every correction the engine posted, in order — the last user message of each call that
    carries one. The retry prompt is what the model actually reads after a rejection.
    """
    out = []
    for call in ep.calls:
        last = call["messages"][-1]["content"] if call["messages"] else ""
        if isinstance(last, str) and "was not a valid action" in last:
            out.append(last)
    return out


def test_the_first_rejection_names_the_field_not_only_the_validator_message(
        make_routine, scripted):
    """`(root): 'say' is a required property` names a property; it does not say what `say` IS.
    The schema's own description does, and the model never sees it — while nine of 37 runs
    earn their first rejection at turn 1, with no earlier turn to learn from.
    """
    ep, status, events = _run(make_routine, scripted, [
        NO_SAY,                                  # rejected: `say` missing
        READ,                                    # …the same turn recovers
        finish(summary="recovered after one rejection"),
    ])
    assert status == "ok"
    corrections = _corrections(ep)
    assert len(corrections) == 1, corrections
    first = corrections[0]
    assert "say" in first
    # the schema's OWN words about the field, read out of the contract so they cannot drift
    described = ACTION_SCHEMA["properties"]["say"]["description"]
    assert described.split(".")[0] in first, (
        "the correction repeats the validator's message and never says what `say` is:\n"
        + first)
    assert _accepted(events) == ["read_file", "finish"]


def test_the_second_identical_rejection_is_named_as_a_repeat_across_turns(
        make_routine, scripted):
    """Two separate turns earn the identical rejection, and the second correction says so, or it
    would be byte-identical to the one that taught nothing."""
    ep, status, events = _run(make_routine, scripted, [
        NO_SAY, READ,                            # turn 1: rejected, then recovered
        NO_SAY, READ,                            # turn 2: the IDENTICAL rejection, again
        finish(summary="two turns earned the same rejection"),
    ])
    assert status == "ok"
    corrections = _corrections(ep)
    assert len(corrections) == 2, corrections
    first, second = corrections
    assert first != second, (
        "the second identical rejection was answered with the identical correction:\n"
        + second)
    assert any(word in second.lower() for word in ("identical", "same", "again")), (
        "the correction for a repeated rejection says nothing about it being a repeat:\n"
        + second)
    assert _accepted(events) == ["read_file", "read_file", "finish"]


def test_a_repeated_rejection_is_retried_with_a_different_ask(make_routine, scripted):
    """"Refuses a second identical rejection" has to mean the next ASK is different, not that
    the run ends. The engine already knows one way to make it different — drop the provider
    grammar, whose signature is exactly a minted object missing a required field — and it
    spends that lever only on the last attempt of a turn. A rejection already earned in this
    run has proven the ask does not work.
    """
    ep, status, _events = _run(make_routine, scripted, [
        NO_SAY, READ,                            # turn 1: the rejection is now known
        NO_SAY, READ,                            # turn 2: earned again
        finish(summary="the repeat was asked differently"),
    ])
    assert status == "ok"
    # the retry AFTER the repeated rejection — the call whose last message is correction #2
    idx = [i for i, c in enumerate(ep.calls)
           if isinstance(c["messages"][-1]["content"], str)
           and "was not a valid action" in c["messages"][-1]["content"]]
    assert len(idx) == 2, idx
    first_retry, repeat_retry = (ep.calls[i] for i in idx)
    assert first_retry["schema"] is not None, "the first retry is the ordinary schema'd ask"
    assert repeat_retry["schema"] is None, (
        "the retry after a rejection this run already earned posted the identical ask again")


def test_a_different_rejection_is_not_treated_as_a_repeat(make_routine, scripted):
    """A run progressing through different mistakes is not repeating itself, and a correction that
    says so would teach the model to ignore it."""
    ep, status, events = _run(make_routine, scripted, [
        NO_SAY, READ,                            # turn 1: `say` missing
        BAD_KIND, READ,                          # turn 2: a different fault entirely
        finish(summary="two different rejections"),
    ])
    assert status == "ok"
    corrections = _corrections(ep)
    assert len(corrections) == 2, corrections
    assert "identical" not in corrections[1].lower(), corrections[1]
    idx = [i for i, c in enumerate(ep.calls)
           if isinstance(c["messages"][-1]["content"], str)
           and "was not a valid action" in c["messages"][-1]["content"]]
    assert ep.calls[idx[1]]["schema"] is not None, (
        "a DIFFERENT rejection is an ordinary one — its retry keeps the schema")
    assert _accepted(events) == ["read_file", "read_file", "finish"]


def test_the_refused_repeat_does_not_end_the_run(make_routine, scripted):
    """A run can earn the same rejection on many turns and recover from each, so a repeat ends
    nothing."""
    ep, status, events = _run(make_routine, scripted, [
        NO_SAY, READ,
        NO_SAY, READ,
        NO_SAY, READ,                            # a THIRD turn earning the same rejection
        finish(summary="still running after three identical rejections"),
    ])
    assert status == "ok"
    assert _accepted(events) == ["read_file", "read_file", "read_file", "finish"]
    assert len(_corrections(ep)) == 3


def test_an_unparseable_reply_is_told_what_the_required_fields_are(make_routine, scripted):
    """A reply with no object has no field to name, and at the first turn there is no earlier one
    to learn from, so the correction states the required fields."""
    ep, status, events = _run(make_routine, scripted, [
        "I'll start by reading the recipe. Let me look at main.md first.",   # prose, no JSON
        READ,                                    # …the same turn recovers
        finish(summary="recovered from an unparseable reply"),
    ], slug="unparser")
    assert status == "ok"
    corrections = _corrections(ep)
    assert len(corrections) == 1, corrections
    first = corrections[0]
    assert "JSON object" in first
    described = [(f, ACTION_SCHEMA["properties"].get(f, {}).get("description", ""))
                 for f in ACTION_SCHEMA["required"]]
    described = [(f, d) for f, d in described if d]
    assert described, "the contract's required fields carry no descriptions to teach with"
    for field, desc in described:
        assert field in first, (field, first)
        assert desc.split(". ")[0].rstrip(".") in first, (
            f"the correction never says what `{field}` is:\n{first}")
    assert _accepted(events) == ["read_file", "finish"]


def test_a_repeat_across_turns_files_repeat_invalid_not_a_second_rejection(
        make_routine, scripted):
    """`repeat_invalid` means the correction taught nothing, so it is filed for a repeat in a later
    turn as well as inside one (F736)."""
    home, _ep, status, events = _run_home(make_routine, scripted, [
        NO_SAY, READ,                            # turn 1: the rejection is earned
        NO_SAY, READ,                            # turn 2: the IDENTICAL message, again
        finish(summary="the repeat was filed as a repeat"),
    ], slug="repeatr")
    assert status == "ok"
    rows = health_events(home, event=wrongturn.EVENT)
    assert [r["reason"] for r in rows] == ["schema_rejected", "repeat_invalid"], rows
    assert [r["turn"] for r in rows] == [1, 2], rows
    assert all(r["reason"] in wrongturn.REASONS for r in rows)
    # …and the transcript says WHICH rejection was a recalled one, so a run can be read back
    recalled = [e for e in events
                if e["type"] == "error" and e["payload"].get("recalled")]
    assert len(recalled) == 1, recalled
    assert _accepted(events) == ["read_file", "read_file", "finish"]


def test_a_repeat_with_nothing_to_quote_does_not_cite_a_field_list_it_lacks(
        make_routine, scripted):
    """A rejected `kind` is an enum that carries NO description in the contract, so `field_help` has
    nothing to say and the correction must not cite a field list it does not hold."""
    ep, status, events = _run(make_routine, scripted, [
        BAD_KIND, READ,                          # turn 1: an unknown kind
        BAD_KIND, READ,                          # turn 2: the IDENTICAL rejection
        finish(summary="a repeat with no field to quote"),
    ], slug="nofieldr")
    assert status == "ok"
    corrections = _corrections(ep)
    assert len(corrections) == 2, corrections
    second = corrections[1]
    assert "ALREADY EARNED THIS IDENTICAL REJECTION" in second, second
    assert "field list above" not in second, (
        "the correction cites a field list it does not carry:\n" + second)
    assert "problem lines above" in second, second
    assert _accepted(events) == ["read_file", "read_file", "finish"]


def test_a_resumed_leg_answers_the_earlier_legs_rejection_as_a_repeat(make_routine, scripted):
    """The memo is rebuilt from the transcript, and the resume note quotes what the last turn
    was refused. Without either, a leg resumed after a turn that spent every attempt is
    corrected from scratch for the very reply that ended the leg before it, and ends the same."""
    d = make_routine(slug="resumr")
    server = server_for(d)
    scripted([NO_SAY, NO_SAY, NO_SAY])            # one turn, every attempt spent
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "failed"

    ep = scripted([NO_SAY, READ, finish(summary="recovered after the resume")])
    status, _ = run_routine(d, server, run_ts=TS, resume_from=TS)
    assert status == "ok"
    # the leg opens knowing what stopped the one before it…
    opening = "\n".join(m["content"] for m in ep.calls[0]["messages"]
                        if isinstance(m["content"], str))
    assert "no reply of its last turn was accepted" in opening
    assert "REFUSED: (root): 'say' is a required property" in opening
    # …and its first repeat is answered as one, naming the turn that first earned it
    [correction] = _corrections(ep)
    assert "ALREADY EARNED THIS IDENTICAL REJECTION" in correction, correction
    assert "at turn 1" in correction
    events, _ = read_events(Path(run_dir) / "transcript.jsonl")
    rejected = [e["payload"] for e in events
                if e["type"] == "error" and e["payload"].get("where") == "schema"]
    assert [r["turn"] for r in rejected] == [1, 1, 1, 1]
    assert rejected[-1].get("recalled") is True
