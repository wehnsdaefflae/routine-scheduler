"""Builders for driving the daemon's RUN-GATE admission path: a routine's check list and its
`scripts/admit.py` predicate, a prior run and its record, a fake engine command that only touches
a marker, and the one call that fires a routine and hands back what became of it. Nothing here
boots or fakes a model; `finish` drives the daemon's runner, and is not the finish ACTION of
`scripted_endpoint`.
"""

from __future__ import annotations

import asyncio
import sys

from rsched.config.rungate import RunGateConfig
from rsched.core.paths import atomic_write_json, read_json
from rsched.daemon import engine_process


def use(cfg, *checks, timeout=60):
    """Give the routine a run gate made of `checks`."""
    cfg.run_gate = RunGateConfig(enabled=True, timeout_s=timeout, checks=list(checks))


def earlier() -> str:
    """A run id one minute ago — never the same second as the fire under test."""
    from datetime import UTC, datetime, timedelta

    from rsched.core.ids import run_ts
    return run_ts(datetime.now(UTC) - timedelta(minutes=1))


def ok_run(cfg, ts, fingerprints=None):
    """A run that finished "ok" at `ts`, with the gate `fingerprints` it left behind."""
    rd = cfg.dir / "runs" / ts
    rd.mkdir(parents=True)
    atomic_write_json(rd / "status.json", {"run_id": f"{cfg.slug}:{ts}", "state": "finished",
                                           "outcome": "ok"})
    if fingerprints is not None:
        atomic_write_json(rd / "gate.json", {"fingerprints": fingerprints})


def script(cfg, body):
    """Write `body` as the routine's own predicate."""
    (cfg.dir / "scripts/admit.py").write_text(body)


def skip_body():
    """A predicate that answers "skip: no new work"."""
    return 'print(\'{"version":1,"decision":"skip","reason":"no new work"}\')'


def fake_engine(monkeypatch, cfg):
    """Replace the engine command with one that only touches the returned marker."""
    marker = cfg.dir / "engine-started"
    monkeypatch.setattr(engine_process, "engine_cmd", lambda *a, **k:
        [sys.executable, "-c", f"from pathlib import Path; Path({str(marker)!r}).touch()"])
    return marker


async def finish(runner, cfg, reason="schedule"):
    """Fire the routine and wait until nothing of it is live: (run id, its ActiveRun, its
    status record)."""
    rid = await runner.fire(cfg, reason=reason)
    run = runner.active["routines", cfg.slug]
    await asyncio.gather(*runner._supervisors)
    assert not runner.is_active("routines", cfg.slug)
    assert runner.semaphore._value == runner.server.max_concurrent_runs
    return rid, run, read_json(run.run_dir / "status.json")
