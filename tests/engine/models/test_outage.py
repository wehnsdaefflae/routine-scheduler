"""A provider outage with no other model to take the turn: waited out for a bounded time, on record,
stopped by an abort, and never entered for a failure that waiting cannot clear.
"""

from __future__ import annotations

import pytest

from failover_builders import TS, catalog_server, wire_endpoints
from rsched.core.paths import read_jsonl
from rsched.endpoints import errorsignal, failover
from rsched.endpoints.base import EndpointError
from rsched.engine.loop.runtime import run_routine
from rsched.engine.models import outage
from rsched.runs.transcript import read_events
from scripted_endpoint import finish, write_file

GATEWAY_502 = ('{"type":"error","error":{"type":"api_error","message":'
               '"The provider failed the request with HTTP 500"}}')


@pytest.fixture(autouse=True)
def _clean_cooldowns():
    failover.reset()
    yield
    failover.reset()


def _down(status: int = 502, body: str = GATEWAY_502) -> EndpointError:
    """What the transport raises once its own tries are spent on this answer."""
    signal = errorsignal.from_body(status, body)
    return EndpointError(f"epB: HTTP {status}: {body}", signal=signal,
                         retryable=errorsignal.retryable(signal))


def _lone_model(routines_home):
    """A server whose instance model has no fallback."""
    server = catalog_server(routines_home)
    server.system_model = "backup"
    return server


def _waits(run_dir) -> list[dict]:
    events, _ = read_events(run_dir / "transcript.jsonl")
    return [e["payload"]["outage"] for e in events
            if e["type"] == "error" and e["payload"].get("outage")]


def _exhaustions(routines_home) -> list[dict]:
    return [e for e in read_jsonl(routines_home / ".control" / "health-events.jsonl")
            if e.get("event") == "model_chain_exhausted"]


def test_a_run_outlives_an_outage_longer_than_the_transports_tries(make_routine, monkeypatch):
    """The model comes back on the third round, the turn it was asked for lands, and the outage is
    one record rather than one per round. Nothing is filed as an exhausted chain."""
    d = make_routine("outage-over")
    eps = wire_endpoints(monkeypatch, server := _lone_model(d.parent), {
        "epB": [write_file("state/probe.txt", say="grounding work"), _down(), _down(),
                finish(summary="the provider came back")]})
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "ok"
    assert len(eps["epB"].replies) == 0
    assert _waits(run_dir) == [{"model": "backup", "patience_s": outage.PATIENCE}]
    assert not failover.is_cooling("epB", "m-b")
    assert _exhaustions(d.parent) == []


def test_an_outage_that_does_not_end_fails_the_run_after_the_patience(make_routine, monkeypatch):
    monkeypatch.setattr(outage, "PATIENCE", 20.0)
    d = make_routine("outage-stays")
    eps = wire_endpoints(monkeypatch, server := _lone_model(d.parent),
                         {"epB": [_down() for _ in range(40)]})
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "failed"
    assert 2 <= 40 - len(eps["epB"].replies) <= 4
    assert "HTTP 502" in (run_dir / "result.md").read_text(encoding="utf-8")
    assert len(_exhaustions(d.parent)) == 1


def test_a_usable_fallback_takes_the_turn_without_a_wait(make_routine, monkeypatch):
    d = make_routine("outage-fallback")
    server = catalog_server(d.parent)
    wire_endpoints(monkeypatch, server, {
        "epA": [_down()],
        "epB": [write_file("state/probe.txt", say="grounding work"), finish(summary="served")]})
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "ok"
    assert _waits(run_dir) == []


def test_an_abort_ends_the_wait(make_routine, monkeypatch):
    """The wait is minutes long in production, so a stopped run may not sit it out."""
    monkeypatch.setattr(outage, "STEP", 100_000.0)
    monkeypatch.setattr("rsched.engine.loop.loop.EngineLoop._aborted",
                        lambda self: len(eps["epB"].calls) > 0)
    d = make_routine("outage-abort")
    eps = wire_endpoints(monkeypatch, server := _lone_model(d.parent), {"epB": [_down()]})
    real = eps["epB"].complete

    def recorded(*args, **kwargs):
        try:
            return real(*args, **kwargs)
        except EndpointError:
            eps["epB"].calls.append({"failed": True})
            raise

    eps["epB"].complete = recorded
    status, _run_dir = run_routine(d, server, run_ts=TS)
    assert status == "aborted"


@pytest.mark.parametrize(("status", "body", "waits"), [
    (502, GATEWAY_502, True),
    (503, "upstream connect error", True),
    (503, "auth_unavailable: no auth available", False),
    (429, '{"error":{"type":"rate_limit_error"}}', False),
    (401, '{"error":{"type":"authentication_error"}}', False),
    (400, '{"error":{"type":"invalid_request_error"}}', False),
])
def test_only_a_server_fault_that_can_clear_is_an_outage(status, body, waits):
    assert outage.is_outage(_down(status, body)) is waits
