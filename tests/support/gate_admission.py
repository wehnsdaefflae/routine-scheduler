"""Builders for driving the daemon's RUN-GATE admission path: writing a routine's
`scripts/admit.py` predicate, the standard skip body, a fake engine command that only touches a
marker, and the one call that fires a routine and hands back its run id, its ActiveRun and its
status record. Four test modules imported these from `test_run_gate`, which made one test file
the owner of the whole admission suite's builders; a private helper of one test file should not
have a second owner (D256). Their own module rather than `tests/support/helpers.py`, which is at 307 of
the 350-line bar and carries no daemon import, and rather than `tests/support/scripted_run.py` or
`tests/support/loop_endpoints.py`, which build SCRIPTED engine runs and FAKE-ENDPOINT loops: a different
seam, because nothing here boots or fakes a model, and `finish` here drives the daemon's runner
rather than building the finish ACTION that conftest's same-named helper builds.

`use`, `earlier` and `ok_run` came here for the same reason, from `test_run_gate_checks`: that
module was the second owner in this family, and the import that found it
(`test_run_gate_written` → `test_run_gate_checks`) is one the design entry never listed. They
belong beside the rest — a check list, a prior run id and a finished run record are the
admission path's own vocabulary, and a caller needs them together or not at all.
"""

from __future__ import annotations

import asyncio
import sys

from rsched.config.rungate import RunGateConfig
from rsched.core.paths import atomic_write_json, read_json
from rsched.daemon import engine_process


def use(cfg, *checks, timeout=60):
    cfg.run_gate = RunGateConfig(enabled=True, timeout_s=timeout, checks=list(checks))


def earlier() -> str:
    """A run id one minute ago — never the same second as the fire under test."""
    from datetime import UTC, datetime, timedelta

    from rsched.core.ids import run_ts
    return run_ts(datetime.now(UTC) - timedelta(minutes=1))


def ok_run(cfg, ts, fingerprints=None):
    rd = cfg.dir / "runs" / ts
    rd.mkdir(parents=True)
    atomic_write_json(rd / "status.json", {"run_id": f"{cfg.slug}:{ts}", "state": "finished",
                                           "outcome": "ok"})
    if fingerprints is not None:
        atomic_write_json(rd / "gate.json", {"fingerprints": fingerprints})


def script(cfg, body):
    (cfg.dir / "scripts/admit.py").write_text(body)


def skip_body():
    return 'print(\'{"version":1,"decision":"skip","reason":"no new work"}\')'


def fake_engine(monkeypatch, cfg):
    marker = cfg.dir / "engine-started"
    monkeypatch.setattr(engine_process, "engine_cmd", lambda *a, **k:
        [sys.executable, "-c", f"from pathlib import Path; Path({str(marker)!r}).touch()"])
    return marker


async def finish(runner, cfg, reason="schedule"):
    rid = await runner.fire(cfg, reason=reason)
    run = runner.active["routines", cfg.slug]   # D247: the map is keyed (home, slug)
    await asyncio.gather(*runner._supervisors)
    assert not runner.is_active("routines", cfg.slug)
    assert runner.semaphore._value == runner.server.max_concurrent_runs
    return rid, run, read_json(run.run_dir / "status.json")
