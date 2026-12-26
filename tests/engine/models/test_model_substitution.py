"""A fallback that steps DOWN in context window is announced to the run: the CAPABILITIES section it
was composed with states the bound model's window, and a run cannot correct a figure it is not
given. The note is durable, given once per window, and seeds itself on a resume (F539)."""

from __future__ import annotations

from types import SimpleNamespace

from failover_builders import catalog_server, wire_endpoints
from rsched.config import ModelRef
from rsched.endpoints.base import EndpointError
from rsched.engine.loop.runtime import run_routine
from rsched.engine.models import substitution
from scripted_endpoint import finish, write_file

TS = "20260717-081500"


def _loop(rungs=1, configured="epA/m-a"):
    """The three things the announcer touches: the counters, the transcript, the message list."""
    events: list[dict] = []
    ctx = SimpleNamespace(
        failover_rungs=rungs, configured_model=configured,
        transcript=SimpleNamespace(event=lambda kind, payload: events.append(
            {"type": kind, **payload})))
    return SimpleNamespace(ctx=ctx, messages=[], _turn_debris=[]), events


def _member(endpoint, model, window):
    return object(), ModelRef(endpoint=endpoint, model=model, name=model,
                              context_tokens=window)


def _notes(loop):
    return [m for m in loop.messages
            if str(m.get("content") or "").startswith("ENGINE NOTE:")]


def test_a_downward_step_is_announced_with_both_windows():
    """Both windows as numbers and both models by name, beside the section the note corrects — and as
    a recorded engine note, never the turn's debris, which is dropped with the turn."""
    loop, events = _loop()
    chain = [_member("epA", "m-a", 200_000), _member("epB", "m-b", 32_768)]
    substitution.announce(loop, chain, chain[0][1], chain[1][1],
                          EndpointError("epA is down: HTTP 503 auth_unavailable"))

    notes = _notes(loop)
    assert len(notes) == 1
    said = str(notes[0]["content"])
    assert "32,768" in said and "200,000" in said
    assert "epB/m-b" in said and "epA/m-a" in said
    assert "CAPABILITIES" in said

    assert notes[0] not in loop._turn_debris
    recorded = [e for e in events if e["type"] == "user_injection"]
    assert recorded and recorded[0]["source"] == "engine"


def test_a_sideways_or_upward_step_says_nothing_about_the_window():
    """Nothing the run was told became false. The switch itself is still said, as the turn's debris."""
    loop, _events = _loop()
    chain = [_member("epA", "m-a", 200_000), _member("epB", "m-b", 200_000),
             _member("epC", "m-c", 400_000)]
    substitution.announce(loop, chain, chain[0][1], chain[1][1], EndpointError("503"))
    substitution.announce(loop, chain, chain[1][1], chain[2][1], EndpointError("402"))

    assert not _notes(loop), "neither rung shrank the window; there is nothing to correct"
    assert sum(1 for m in loop.messages
               if "MODEL FAILOVER" in str(m.get("content") or "")) == 2


def test_the_step_is_measured_against_the_bound_model_not_the_previous_rung():
    """200k, 200k, 32k: the last step falls from a model the run was never told of. What counts is
    the figure it was given."""
    loop, _events = _loop(rungs=2)
    chain = [_member("epA", "m-a", 200_000), _member("epB", "m-b", 200_000),
             _member("epC", "m-c", 32_768)]
    substitution.announce(loop, chain, chain[1][1], chain[2][1], EndpointError("402"))

    notes = _notes(loop)
    assert len(notes) == 1 and "200,000" in str(notes[0]["content"])


def test_the_correction_is_given_once_per_window_and_survives_a_resume():
    """One wrong figure needs one correction. The floor rides the note's record, so a resumed leg
    does not repeat what its replayed prompt carries, and a further step down is still news."""
    loop, events = _loop()
    chain = [_member("epA", "m-a", 200_000), _member("epB", "m-b", 100_000),
             _member("epC", "m-c", 100_000)]
    substitution.announce(loop, chain, chain[0][1], chain[1][1], EndpointError("503"))
    substitution.announce(loop, chain, chain[1][1], chain[2][1], EndpointError("402"))
    assert len(_notes(loop)) == 1, "the second rung costs the run no window it was not told"

    recorded = [e for e in events if e["type"] == "user_injection"]
    assert recorded[0]["substitution_floor"] == 100_000

    # a resumed leg: the guards start empty, then are seeded from the events in scope
    resumed, _ = _loop()
    substitution.rebuild(resumed, [{"type": "user_injection", "payload": p}
                                   for p in [{"text": "…", "source": "engine",
                                              "substitution_floor": 100_000}]])
    substitution.announce(resumed, chain, chain[1][1], chain[2][1], EndpointError("402"))
    assert not _notes(resumed)
    # …and a further step DOWN is still announced, because that one is new information
    smaller = (*chain, _member("epD", "m-d", 32_768))
    substitution.announce(resumed, list(smaller), smaller[2][1], smaller[3][1],
                          EndpointError("503"))
    assert len(_notes(resumed)) == 1 and "32,768" in str(_notes(resumed)[0]["content"])


def test_the_smaller_window_is_still_in_the_prompt_the_turn_after(make_routine, monkeypatch):
    """End to end: the primary dies, a half-sized fallback serves the rest, and its SECOND turn still
    reads the note while the failover notice is gone."""
    d = make_routine("substitution-window")
    server = catalog_server(d.parent)
    server.models["prime"].context_tokens = 200_000
    server.models["backup"].context_tokens = 100_000
    eps = wire_endpoints(monkeypatch, server, {
        "epA": [EndpointError("epA is down: HTTP 503 auth_unavailable")],
        "epB": [write_file("state/probe.txt", say="grounding work"),
                finish(summary="served by the backup model")]})
    status, _run_dir = run_routine(d, server, run_ts=TS)
    assert status == "ok"
    assert len(eps["epB"].calls) == 2, "the backup served the inherited turn and the next one"

    later = eps["epB"].calls[1]["messages"]
    assert not [m for m in later if "MODEL FAILOVER" in str(m.get("content") or "")]

    window_notes = [str(m.get("content") or "") for m in later
                    if str(m.get("content") or "").startswith("ENGINE NOTE:")
                    and "CONTEXT WINDOW" in str(m.get("content") or "")]
    assert len(window_notes) == 1
    said = window_notes[0]
    assert "100,000" in said and "200,000" in said
    assert "epB/m-b" in said and "epA/m-a" in said
