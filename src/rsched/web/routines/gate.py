"""The run gate on the routine page: the check vocabulary its editor renders from, and "Test the
gate now".

A test goes through the path a scheduled fire takes (`admission.decide`), so what it says is what
the next fire would do. It starts no run and leaves no trace: its run directory is thrown away,
and with it the fingerprints only an ADMITTED run may leave as the baseline.
"""

from __future__ import annotations

import asyncio
import shutil
import tempfile
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from rsched.config.rungate import RunGateConfig
from rsched.daemon.active_runs import ActiveRun
from rsched.runs import isolation
from rsched.scheduling.gates import admission
from rsched.scheduling.gates import checks as gate_checks

from .lookup import routine_info, server_of

router = APIRouter(tags=["gate"])


@router.get("/gate/kinds")
def gate_kinds() -> dict:
    """Every check a gate may list: what it answers and its parameters."""
    return {"kinds": {kind: {"meaning": meaning,
                             "params": {name: {"type": typ, "required": req, "help": help_}
                                        for name, (typ, req, help_) in spec.items()}}
                      for kind, (meaning, spec) in gate_checks.KINDS.items()}}


class TestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # the gate as the page currently shows it — possibly not saved yet; absent = the saved one
    run_gate: dict | None = None


def _stderr_tail(run_dir: Path) -> str:
    path = run_dir / "gate-stderr.txt"
    return path.read_text(encoding="utf-8")[-2000:] if path.is_file() else ""


@router.post("/routines/{slug}/gate/test")
async def test_gate(request: Request, slug: str, body: TestBody) -> dict:
    info = routine_info(request, slug)
    cfg = info.cfg.model_copy(deep=True)
    if body.run_gate is not None:
        try:
            cfg.run_gate = RunGateConfig.model_validate({**body.run_gate, "enabled": True})
        except ValueError as exc:
            raise HTTPException(422, f"run_gate: {exc}") from exc
    if not cfg.run_gate.checks:
        raise HTTPException(422, "the gate lists no checks to test")
    # asked before anything is: the predicate of a routine that works in the virtual machine runs
    # there, and a fire that could not would never reach its gate
    if why := isolation.refusal(server_of(request), cfg):
        return {"decision": "error", "checks": [], "asked_of": [], "stderr": "",
                "reason": f"a scheduled fire would be refused before its gate: {why}"}
    # This one stays in /tmp where the engine's other scratch folders moved under the routine's
    # own directory: nothing here is ever shown to a command. It is the throwaway run dir of a
    # gate TEST, read on the host alone (gate.json, status.json, gate-stderr.txt), and the
    # context a check is given carries the routine's dir and the homes, never this path.
    tmp = Path(tempfile.mkdtemp(prefix="gate-test-"))
    run = ActiveRun(slug=slug, run_id=f"{slug}:gate-test", run_ts="gate-test", run_dir=tmp)
    meta: dict = {}
    # Every check the gate consists of. It stops at the first that finds work, so the page needs
    # this to show the rest as not asked rather than as absent.
    asked_of = [str(c.get("kind")) for c in cfg.run_gate.checks if c.get("kind")]
    try:
        async with asyncio.timeout(cfg.run_gate.timeout_s):
            decision = await admission.decide(run, cfg, server_of(request), "test", meta)
        return {"decision": decision["decision"], "reason": decision["reason"],
                "checks": meta.get("checks") or [], "asked_of": asked_of,
                "stderr": _stderr_tail(tmp)}
    except TimeoutError:
        return {"decision": "error", "checks": [], "asked_of": asked_of,
                "reason": f"the gate did not answer within {cfg.run_gate.timeout_s}s — a "
                          "scheduled fire would be ADMITTED unjudged, costing a whole run"}
    except Exception as exc:
        return {"decision": "error", "checks": meta.get("checks") or [], "asked_of": asked_of,
                "reason": f"a scheduled fire would be ADMITTED unjudged: {exc}",
                "stderr": _stderr_tail(tmp)}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
