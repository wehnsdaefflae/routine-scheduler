"""A run whose model fails mid-turn, over the real registry with scripted endpoints: the next member serves
the turn and is told so, an empty or refused reply advances the chain too, and every switch, refusal
and exhaustion is on record.
"""

from __future__ import annotations

import json

import yaml

from failover_builders import TS, catalog_server, wire_endpoints
from rsched.config import DEFAULT_MODEL_MAX_TOKENS, EndpointConfig, ModelConfig, ServerConfig
from rsched.core.paths import read_jsonl
from rsched.endpoints import failover
from rsched.endpoints.base import Completion, EndpointError
from rsched.engine.loop.runtime import run_routine
from rsched.runs.transcript import read_events
from scripted_endpoint import finish, write_file


def _health_events(routines_home, event: str) -> list[dict]:
    stream = routines_home / ".control" / "health-events.jsonl"
    return [e for e in read_jsonl(stream) if e.get("event") == event]


def test_run_fails_over_to_fallback_model(make_routine, monkeypatch):
    d = make_routine("failover")
    server = catalog_server(d.parent)
    eps = wire_endpoints(monkeypatch, server, {
        "epA": [EndpointError("epA is down")],
        "epB": [write_file("state/probe.txt", say="grounding work"),
                finish(summary="served by the backup model")]})
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "ok"
    # turn 1: prime fails mid-turn → backup serves it; turn 2: the cooling primary is
    # skipped at RESOLVE time, so epA is probed exactly once for the whole run
    assert len(eps["epA"].calls) == 1 and len(eps["epB"].calls) == 2
    # each call carried ITS model's resolved max_tokens (prime 9000, backup the default)
    assert eps["epA"].calls[0]["max_tokens"] == 9000
    assert eps["epB"].calls[0]["max_tokens"] == DEFAULT_MODEL_MAX_TOKENS
    events, _ = read_events(run_dir / "transcript.jsonl")
    switch = [e for e in events if e["type"] == "error" and e["payload"].get("failover")]
    assert switch and switch[0]["payload"]["failover"] == {
        "from": "prime", "to": "backup", "cooldown_s": failover.COOLDOWN_S}
    # every turn is attributed to the model that actually served it
    turns = [e for e in events if e["type"] == "assistant_action"]
    assert [t["usage"]["model"] for t in turns] == ["epB/m-b", "epB/m-b"]
    assert failover.is_cooling("epA", "m-a")   # the failed provider is cooling


def test_the_fallback_model_is_told_it_is_the_fallback(make_routine, monkeypatch):
    """The switch must reach the RUNNING model, not only its readers (D146)."""
    d = make_routine("failover-told")
    server = catalog_server(d.parent)
    eps = wire_endpoints(monkeypatch, server, {
        "epA": [EndpointError("epA is down")],
        "epB": [write_file("state/probe.txt", say="grounding work"),
                finish(summary="served by the backup model")]})
    status, _run_dir = run_routine(d, server, run_ts=TS)
    assert status == "ok"

    # the backup's FIRST call is the turn it inherited: the notice must already be in it
    inherited = eps["epB"].calls[0]["messages"]
    notices = [m for m in inherited
               if "MODEL FAILOVER" in str(m.get("content") or "")]
    assert notices, (
        "the fallback model was handed the turn with no notice that it is the fallback — "
        "every record of the switch went to readers after the fact")
    said = str(notices[-1]["content"])
    # models are named as the engine names them everywhere else: <endpoint>/<model>
    assert "m-a" in said and "m-b" in said, (
        "the notice must name both models: the one that failed and the one now serving")
    assert "one rung" in said, "the notice must say how far down the chain the run now is"
    assert "not a judgment about the work" in said, (
        "a model told only that it is the fallback may read the switch as a verdict on its "
        "own output")

    # appended ONCE at the switch, never re-rendered per turn: the turn's debris is dropped on
    # success, and the transcript's error event keeps the durable record
    assert sum(1 for m in inherited
               if "MODEL FAILOVER" in str(m.get("content") or "")) == 1


def test_a_verdict_after_failover_names_the_configured_model_too(make_routine, monkeypatch):
    """An engine-authored failure verdict says WHICH model it indicts: after a failover the
    configured one was unreachable, and advice to pick a stronger model would be false."""
    d = make_routine("verdict-names-both")
    server = catalog_server(d.parent)
    # epA dies; epB then returns four turns that each need a schema retry, tripping the storm
    bad = {"kind": "util", "name": "300", "args": [], "timeout_s": 0, "say": "shifted"}
    eps = wire_endpoints(monkeypatch, server, {
        "epA": [EndpointError("epA is down: HTTP 503 auth_unavailable")],
        "epB": [dict(bad) for _ in range(40)]})
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "failed"
    assert eps["epA"].calls, "the primary must have been tried"

    summary = (run_dir / "result.md").read_text(encoding="utf-8")
    # <endpoint>/<model>, the form the engine uses for a model everywhere else
    assert "m-a" in summary, (
        "the verdict never names the CONFIGURED model, so it reads as an indictment of the "
        "model the operator chose")
    assert "m-b" in summary, "the verdict must name the model that actually served and failed"
    assert "rung" in summary, "the verdict must say how far down the chain the run got"
    assert "pick a stronger model" not in summary, (
        "after a failover, 'pick a stronger model' is false advice: the configured model IS "
        "the strong one and it was unreachable")
    assert "was unreachable" in summary, (
        "the verdict must say WHY the advice does not apply, not merely withhold it")
    # and the advice clause is separated from the phrase before it
    assert "schema The configured" not in summary


def test_a_verdict_without_failover_keeps_its_short_form(make_routine, monkeypatch):
    """When nothing failed over, the model that failed IS the configured one and the advice is
    exactly right, so an ordinary failure stays short."""
    d = make_routine("verdict-short-form")
    server = catalog_server(d.parent)
    bad = {"kind": "util", "name": "300", "args": [], "timeout_s": 0, "say": "shifted"}
    wire_endpoints(monkeypatch, server, {"epA": [dict(bad) for _ in range(40)],
                                "epB": [finish(summary="unused")]})
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "failed"
    summary = (run_dir / "result.md").read_text(encoding="utf-8")
    assert "pick a stronger model" in summary
    assert "rung" not in summary and "now serving" not in summary


def test_a_field_shifted_util_action_is_told_it_is_field_shifted(make_routine, monkeypatch):
    """The correction names the fault, values one key out of place, and not the one field that
    happened to carry a constraint."""
    d = make_routine("field-shift-named")
    server = catalog_server(d.parent)
    bad = {"kind": "util", "name": "300",
           "args": ["https://example.invalid/", "--source", "steward"],
           "timeout_s": 0, "say": "shifted"}
    # A rejected action consumes one schema ATTEMPT inside the turn, not a turn — so the
    # first bad reply is followed by a correction and a second attempt on the SAME turn.
    eps = wire_endpoints(monkeypatch, server, {
        "epA": [dict(bad),
                write_file("state/probe.txt", say="corrected on the second attempt"),
                finish(summary="recovered after being told what was wrong")],
        "epB": [finish(summary="unused")]})
    run_routine(d, server, run_ts=TS)

    # the SECOND attempt's prompt carries the correction written for the first
    corrections = [str(m.get("content") or "")
                   for m in eps["epA"].calls[1]["messages"]
                   if m.get("role") == "user"
                   and "was not a valid action" in str(m.get("content") or "")]
    assert corrections, "no retry correction reached the model"
    said = corrections[-1]
    assert "FIELD SHIFT" in said, (
        "the correction named only the schema problem; a field-shifted object needs to be "
        "told that its values are one key out of place")
    assert "'300'" in said or '"300"' in said, (
        "the correction must quote the value that cannot be a util name")
    assert "Rebuild the action" in said


def test_run_fails_when_chain_exhausted(make_routine, monkeypatch):
    d = make_routine("exhausted")
    server = catalog_server(d.parent)
    wire_endpoints(monkeypatch, server, {
        "epA": [EndpointError("epA is down")],
        "epB": [EndpointError("epB is down too")]})
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "failed"
    events, _ = read_events(run_dir / "transcript.jsonl")
    fin = next(e for e in events if e["type"] == "finish")
    assert "Endpoint failure" in fin["payload"]["summary"]


def test_exhausted_chain_names_the_first_rung_not_only_the_last(make_routine, monkeypatch):
    """The failure line names what STARTED the collapse, not just what ended it (F566)."""
    d = make_routine("firstrung")
    server = catalog_server(d.parent)
    wire_endpoints(monkeypatch, server, {
        "epA": [EndpointError("HTTP 503: auth_unavailable: no auth available")],
        "epB": [EndpointError("timed out")]})
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "failed"
    events, _ = read_events(run_dir / "transcript.jsonl")
    summary = next(e for e in events if e["type"] == "finish")["payload"]["summary"]
    assert "auth_unavailable" in summary, (
        f"the failure named only the last rung; the 503 that started it is missing: {summary!r}")
    assert "epA/m-a" in summary, (
        f"the failure must name WHICH model failed first, by endpoint/model: {summary!r}")
    assert "timed out" in summary, (
        f"the last rung's error must survive too — it is what finally ended the run: {summary!r}")


def test_resolve_time_avoidance_skips_cooling_primary(make_routine, monkeypatch):
    d = make_routine("avoid")
    server = catalog_server(d.parent)
    eps = wire_endpoints(monkeypatch, server, {
        "epA": [],   # any call to epA would AssertionError (out of replies)
        "epB": [write_file("state/probe.txt", say="grounding work"),
                finish(summary="straight to the backup")]})
    failover.mark_failed("epA", "m-a")
    status, _ = run_routine(d, server, run_ts=TS)
    assert status == "ok"
    assert eps["epA"].calls == []   # never probed while cooling


def test_empty_completions_fail_over_to_fallback(make_routine, monkeypatch):
    """Two consecutive EMPTY completions from one model engage the failover chain exactly
    like a hard EndpointError — same-model blind retries can never fix a broken model, so
    the turn moves on and the model cools. (A refusal-shaped stop never reaches this
    path — it advances the chain on the FIRST occurrence, see the refusal tests below.)"""
    d = make_routine("emptyfo")
    server = catalog_server(d.parent)
    unread = {"unread": "thinking, tool_use 'mcp__a_b__c_action' (input: dict)"}
    eps = wire_endpoints(monkeypatch, server, {
        "epA": [Completion(text=""),
                Completion(text="", stop_reason="tool_use", stop_details=unread)],
        "epB": [write_file("state/probe.txt", say="grounding work"),
                finish(summary="served by the backup model")]})
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "ok"
    assert len(eps["epA"].calls) == 2       # exactly two empties, then the chain advances
    events, _ = read_events(run_dir / "transcript.jsonl")
    empties = [e for e in events if e["type"] == "error"
               and "empty completion (no content" in e["payload"].get("message", "")]
    assert len(empties) == 2
    assert "stop_reason=unreported" in empties[0]["payload"]["message"]
    # what an unreadable reply carried reaches the transcript, not only that it was empty
    assert "stop_reason=tool_use" in empties[1]["payload"]["message"]
    assert "tool_use 'mcp__a_b__c_action' (input: dict)" in empties[1]["payload"]["message"]
    switch = [e for e in events if e["type"] == "error" and e["payload"].get("failover")]
    assert switch and switch[0]["payload"]["failover"]["to"] == "backup"
    assert failover.is_cooling("epA", "m-a")
    turns = [e for e in events if e["type"] == "assistant_action"]
    assert [t["usage"]["model"] for t in turns] == ["epB/m-b", "epB/m-b"]


def test_refusal_advances_chain_immediately(make_routine, monkeypatch):
    """A classifier refusal is NEVER retried against the same model: the FIRST one emits a
    refusal-marked transcript error and advances the chain, and the refused model cools."""
    d = make_routine("refusalfo")
    server = catalog_server(d.parent)
    eps = wire_endpoints(monkeypatch, server, {
        "epA": [Completion(text="", stop_reason="refusal",
                           stop_details={"type": "refusal", "category": "cyber",
                                         "explanation": "declined by the classifier"})],
        "epB": [write_file("state/probe.txt", say="grounding work"),
                finish(summary="served by the backup model")]})
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "ok"
    assert len(eps["epA"].calls) == 1       # ONE refusal — no same-model retry, ever
    events, _ = read_events(run_dir / "transcript.jsonl")
    refusals = [e for e in events if e["type"] == "error" and e["payload"].get("refusal")]
    assert len(refusals) == 1
    assert refusals[0]["payload"]["refusal"]["category"] == "cyber"
    assert refusals[0]["payload"]["refusal"]["explanation"] == "declined by the classifier"
    assert "category=cyber" in refusals[0]["payload"]["message"]
    switch = [e for e in events if e["type"] == "error" and e["payload"].get("failover")]
    assert switch and switch[0]["payload"]["failover"]["to"] == "backup"
    assert failover.is_cooling("epA", "m-a")
    turns = [e for e in events if e["type"] == "assistant_action"]
    assert [t["usage"]["model"] for t in turns] == ["epB/m-b", "epB/m-b"]


def test_refusal_without_fallback_fails_run_honestly(make_routine, monkeypatch):
    """With no fallback and no uncensored role the run dies naming the refusal and its category,
    never as an empty completion or an invalid action."""
    d = make_routine("refusalsolo")
    server = ServerConfig(
        endpoints={"epA": EndpointConfig(name="epA", kind="openai",
                                         base_url="http://127.0.0.1:1/v1")},
        models={"solo": ModelConfig(name="solo", endpoint="epA", model="m-a")},
        system_model="solo")
    server.routines_home = d.parent
    server.libraries_home = d.parent.parent / "test-library"
    wire_endpoints(monkeypatch, server, {
        "epA": [Completion(text="", stop_reason="refusal",
                           stop_details={"category": "bio"})]})
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "failed"
    events, _ = read_events(run_dir / "transcript.jsonl")
    refusals = [e for e in events if e["type"] == "error" and e["payload"].get("refusal")]
    assert refusals and refusals[0]["payload"]["refusal"]["category"] == "bio"
    fin = next(e for e in events if e["type"] == "finish")
    assert "refused the turn" in fin["payload"]["summary"]
    assert "category=bio" in fin["payload"]["summary"]
    assert "no usable fallback" in fin["payload"]["summary"]
    assert "empty completion" not in fin["payload"]["summary"]
    assert "valid action" not in fin["payload"]["summary"]


def test_classifier_refusal_is_taken_over_by_uncensored(make_routine, monkeypatch):
    """The uncensored role is a WORKING model: a refused turn is re-issued to it WHOLE and its
    output IS the turn's action. The refusal is flagged with its back-off window, and the
    refused model is not blind-retried."""
    d = make_routine("uncensoredfail")
    cfg = yaml.safe_load((d / "routine.yaml").read_text(encoding="utf-8"))
    cfg["models"] = {"uncensored": "unc"}
    (d / "routine.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
    server = catalog_server(d.parent)
    server.endpoints["epU"] = EndpointConfig(name="epU", kind="openai",
                                             base_url="http://127.0.0.1:3/v1")
    server.models["unc"] = ModelConfig(name="unc", endpoint="epU", model="m-u")
    eps = wire_endpoints(monkeypatch, server, {
        "epA": [Completion(text="", stop_reason="refusal",
                           stop_details={"category": "cyber"}),
                finish(summary="the regular model is back - the hand-back turn")],
        "epB": [finish(summary="unused - the takeover serves before any fallback")],
        "epU": [write_file("state/unc.txt", say="the uncensored model serves the turn")]})
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "ok"
    assert len(eps["epA"].calls) == 2   # one refusal, then the clean hand-back turn
    assert len(eps["epU"].calls) == 1   # the uncensored model serves the refused turn
    events, _ = read_events(run_dir / "transcript.jsonl")
    flags = [e for e in events if e["type"] == "refusal"]
    assert len(flags) == 1 and flags[0]["payload"]["where"] == "loop"
    assert flags[0]["payload"]["takeover"] is True
    assert flags[0]["payload"]["window"] == 1
    turns = [e for e in events if e["type"] == "assistant_action"]
    assert [t["usage"]["model"] for t in turns] == ["epU/m-u", "epA/m-a"]
    status_json = json.loads((run_dir / "status.json").read_text(encoding="utf-8"))
    assert status_json["referrals"] == 1
    assert status_json["refusal_level"] == 0     # the clean hand-back reset the episode
    assert status_json["takeover_left"] == 0


def test_chain_exhaustion_reaches_the_health_stream(make_routine, monkeypatch):
    """The transcript names a switch per run and nothing aggregates it, so an exhausted chain is a
    health event of its own: it is what makes a fleet's cooldown visible to a sweep (F491)."""
    d = make_routine("exhausted-health")
    server = catalog_server(d.parent)
    wire_endpoints(monkeypatch, server, {
        "epA": [EndpointError("epA is down")],
        "epB": [EndpointError("epB is down too")]})
    status, _run_dir = run_routine(d, server, run_ts=TS)
    assert status == "failed"

    events = _health_events(d.parent, "model_chain_exhausted")
    assert events, (
        "a chain exhaustion emitted no health event — the one signal that would make the "
        "fleet's cooldown tax visible to an audit sweep")
    ev = events[-1]
    assert ev["routine"] == "exhausted-health"
    # the two models are STRUCTURED fields, not prose: "which model is burning the fleet's
    # time, and since when" has to be answerable by a filter
    assert ev["model"] == "prime"
    assert ev["last_model"] == "backup"
    assert "epB is down too" in ev["detail"]


def test_every_failover_reaches_the_health_stream(make_routine, monkeypatch):
    """A switch the chain ABSORBS is expensive and invisible: the run finishes `ok`, so without an
    event of its own nothing records that the primary stopped serving."""
    d = make_routine("failover-health")
    server = catalog_server(d.parent)
    wire_endpoints(monkeypatch, server, {
        "epA": [EndpointError("epA: HTTP 429: usage_limit_reached")],
        "epB": [write_file("state/probe.txt", say="grounding work"),
                finish(summary="served by the backup model")]})
    status, _run_dir = run_routine(d, server, run_ts=TS)
    assert status == "ok"          # the chain absorbed it — nothing else would report this

    events = _health_events(d.parent, "model_failover")
    assert events, "a mid-run model switch emitted no health event"
    ev = events[-1]
    assert ev["routine"] == "failover-health"
    # structured, so a sweep can ask "what is the fleet running on today" with a filter
    assert ev["model"] == "prime"              # the chain HEAD is the grouping key
    assert ev["from_model"] == "prime" and ev["to_model"] == "backup"
    assert ev["reason"] == "rate_limit"        # a quota, not an outage — the classes differ


def test_a_run_whose_whole_chain_failed_survives_on_the_recovered_head(make_routine,
                                                                      monkeypatch):
    """A two-member chain: the head fails, the fallback serves and then fails too, and the head's
    cooldown has lapsed by then, so the run goes back to it instead of dying beside a model that
    can serve."""
    from failover_builders import TS

    # Both failures happen microseconds apart, so a SHORT cooldown would make this a race with
    # the clock. A zero-length one is a mark that has already lapsed when the chain runs out.
    monkeypatch.setattr(failover, "cooldown_for", lambda exc: 0.0)
    d = make_routine("last-resort")
    server = catalog_server(d.parent)
    eps = wire_endpoints(monkeypatch, server, {
        # the head fails, serves again after the reach-back, and does the run's work there
        "epA": [EndpointError("epA is down"),
                write_file("state/probe.txt", say="grounding work"),
                finish(summary="served after the chain reached back to me")],
        "epB": [EndpointError("epB is down too")]})

    status, run_dir = run_routine(d, server, run_ts=TS)

    assert status == "ok", "the run died although its head had recovered"
    assert len(eps["epA"].calls) == 3 and len(eps["epB"].calls) == 1
    events, _ = read_events(run_dir / "transcript.jsonl")
    switches = [e["payload"]["failover"] for e in events
                if e["type"] == "error" and e["payload"].get("failover")]
    assert [s["to"] for s in switches] == ["backup", "prime"], switches
    # the forward switch keeps its plain payload; only the reach-back is marked
    assert "last_resort" not in switches[0]
    assert switches[1]["last_resort"] is True
    # and the run never filed a chain exhaustion, because the chain was not exhausted
    assert _health_events(server.routines_home, "model_chain_exhausted") == []
