"""A classifier refusal that a gateway forwards as an HTTP 400 is a refusal all the same: it has no
completion and no stop reason, so the message the provider wrote is judged, and the uncensored
model takes the turn over before the fallback chain is walked. Any other 400 walks the chain."""

from __future__ import annotations

import json

import yaml

from failover_builders import catalog_server, wire_endpoints
from helpers import read_events
from rsched.config import EndpointConfig, ModelConfig
from rsched.endpoints.base import EndpointError
from rsched.engine.loop.runtime import run_routine
from rsched.engine.models import refusal as refusal_mod
from scripted_endpoint import finish, write_file

TS = "20260717-080000"


#: The forwarded shape the gateway produces: the provider's 400 body, verbatim in the
#: message — `claude refusal (bio)` with an invalid_request_error type and no code field.
FORWARDED_400 = EndpointError(
    'otari: HTTP 400: {"type":"error","error":{"type":"invalid_request_error",'
    '"message":"claude refusal (bio)"}}')


def _rig(make_routine, monkeypatch, models: dict, ep_a: list, ep_b: list,
         ep_u: list | None = None, refusal_texts: tuple[str, ...] = ()):
    """A run of a routine bound to `models`, over scripted endpoints: `(status, run_dir, eps,
    server)`. The scripted transport answers the refusal classifier out of band, so `refusal_texts`
    decides here which forwarded messages read as a refusal; the classifier has tests of its own."""
    def fake_classify(ctx, reply):
        return any(t in reply for t in refusal_texts) if refusal_texts else False
    monkeypatch.setattr(refusal_mod, "_classify", fake_classify)
    d = make_routine("transportrefusal")
    cfg = yaml.safe_load((d / "routine.yaml").read_text(encoding="utf-8"))
    cfg["models"] = models
    (d / "routine.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
    server = catalog_server(d.parent)
    if ep_u is not None:
        server.endpoints["epU"] = EndpointConfig(kind="openai", base_url="http://127.0.0.1:3/v1")
        server.endpoints["epU"].name = "epU"
        server.models["unc"] = ModelConfig(endpoint="epU", model="m-u")
        server.models["unc"].name = "unc"
    eps = wire_endpoints(monkeypatch, server, {"epA": ep_a, "epB": ep_b, **({"epU": ep_u} if ep_u else {})})
    status, run_dir = run_routine(d, server, run_ts=TS)
    return status, run_dir, eps, server


def test_a_forwarded_400_refusal_arms_the_uncensored_takeover_before_the_chain(
        make_routine, monkeypatch):
    """The refused turn goes to the uncensored model, the fallback is never asked, and the regular
    model's clean next turn ends the episode."""
    status, run_dir, eps, _ = _rig(
        make_routine, monkeypatch,
        models={"main": "prime", "uncensored": "unc"},
        ep_a=[FORWARDED_400, finish(summary="the regular model is back — the hand-back turn")],
        ep_b=[finish(summary="unused — the takeover serves before any fallback")],
        ep_u=[write_file("state/unc.txt", say="the uncensored model serves the turn")],
        refusal_texts=("claude refusal",))
    assert status == "ok"
    # the 400 armed the takeover BEFORE the chain: backup (epB) never served, prime (epA)
    # sees the one refused turn then the clean hand-back, unc (epU) serves the refused turn
    assert len(eps["epA"].calls) == 2
    assert eps["epB"].calls == []
    assert len(eps["epU"].calls) == 1
    events, _ = read_events(run_dir / "transcript.jsonl")
    flags = [e for e in events if e["type"] == "refusal"]
    assert len(flags) == 1
    assert flags[0]["payload"]["where"] == "loop"
    assert flags[0]["payload"]["takeover"] is True
    turns = [e for e in events if e["type"] == "assistant_action"]
    assert [t["usage"]["model"] for t in turns] == ["epU/m-u", "epA/m-a"]
    status_json = json.loads((run_dir / "status.json").read_text(encoding="utf-8"))
    assert status_json["referrals"] == 1
    assert status_json["refusal_level"] == 0    # the clean hand-back reset the episode
    assert status_json["takeover_left"] == 0


def test_a_400_that_is_not_a_refusal_keeps_the_chain_walk(make_routine, monkeypatch):
    """A stray field in the request is transport noise: plain failover, no refusal on record."""
    stray_field = EndpointError(
        'otari: HTTP 400: {"type":"error","error":{"type":"invalid_request_error",'
        '"message":"extra_fields is not permitted"}}')
    status, run_dir, eps, _ = _rig(
        make_routine, monkeypatch,
        models={"main": "prime", "uncensored": "unc"},
        ep_a=[stray_field],
        ep_b=[write_file("state/backup.txt", say="the backup model serves the failover turn"),
              finish(summary="the backup model finishes — the chain absorbed the noise")],
        ep_u=[finish(summary="unused — the chain walked, no takeover")],
        refusal_texts=("claude refusal",))
    assert status == "ok"           # the chain absorbed the noise: plain failover
    assert len(eps["epA"].calls) == 1     # prime refused its one turn (the 400)
    assert len(eps["epB"].calls) == 2     # backup served the failover turn, then the finish
    assert eps["epU"].calls == []         # the uncensored model was never asked
    events, _ = read_events(run_dir / "transcript.jsonl")
    flags = [e for e in events if e["type"] == "refusal"]
    assert flags == []                   # no refusal event: this was a transport failure
    turns = [e for e in events if e["type"] == "assistant_action"]
    assert [t["usage"]["model"] for t in turns] == ["epB/m-b", "epB/m-b"]


def test_no_uncensored_role_keeps_the_chain_walk(make_routine, monkeypatch):
    """The refusal is recorded with why nothing took over, the chain is walked, and the run fails
    when it ends."""
    status, run_dir, _eps, _ = _rig(
        make_routine, monkeypatch,
        models={"main": "prime"},
        ep_a=[FORWARDED_400],
        ep_b=[EndpointError("otari: HTTP 502: all upstream providers failed")],
        ep_u=None,
        refusal_texts=("claude refusal",))
    assert status == "failed"           # the chain died: honest failure, no takeover to arm
    events, _ = read_events(run_dir / "transcript.jsonl")
    flags = [e for e in events if e["type"] == "refusal"]
    assert len(flags) == 1
    assert flags[0]["payload"]["takeover"] is False
    assert "no uncensored model configured" in flags[0]["payload"]["takeover_error"]


def test_the_takeover_served_turn_keeps_the_back_off_episode(make_routine, monkeypatch):
    """A turn the takeover served proves nothing about the regular model, so a second refusal
    escalates to the wider window."""
    status, run_dir, eps, _ = _rig(
        make_routine, monkeypatch,
        models={"main": "prime", "uncensored": "unc"},
        ep_a=[FORWARDED_400, FORWARDED_400,
              finish(summary="the regular model is back — the hand-back turn")],
        ep_b=[finish(summary="unused — the takeover serves before any fallback")],
        ep_u=[write_file("state/u1.txt", say="the uncensored model serves refused turn 1"),
              write_file("state/u2.txt", say="the uncensored model serves refused turn 2"),
              write_file("state/u3.txt", say="the widened window's second turn")],
        refusal_texts=("claude refusal",))
    assert status == "ok"
    assert eps["epB"].calls == []
    events, _ = read_events(run_dir / "transcript.jsonl")
    flags = [e["payload"] for e in events if e["type"] == "refusal"]
    assert [(f["level"], f["window"]) for f in flags] == [(1, 1), (2, 2)]
    turns = [e for e in events if e["type"] == "assistant_action"]
    assert [t["usage"]["role"] for t in turns] == [
        "uncensored", "uncensored", "uncensored", "main"]
