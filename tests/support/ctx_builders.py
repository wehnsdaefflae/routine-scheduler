"""The REAL `RunContext` for a test that has no scaffolded routine dir to load one from:
`make_ctx`. (`helpers.run_context` builds one over a routine already on disk.) It is the real
class, never a namespace of the three fields a test happens to read: a stand-in's field list
drifts the moment `RunContext` grows one, and production then grows guards against its fixtures.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from helpers import server_config
from rsched.config import RoutineConfig, ServerConfig
from rsched.endpoints import EndpointRegistry
from rsched.engine.budgets.ledger import Budgets
from rsched.engine.loop.run_context import RunContext
from rsched.runs.transcript import Transcript


def make_ctx(home: Path, *, slug: str = "a-routine", run_ts: str = "20261217-120000",
             server: ServerConfig | None = None, models: dict | None = None,
             registry: object = None, routine_dir: Path | None = None,
             routine_overrides: dict | None = None, **fields: Any) -> RunContext:
    """A real root `RunContext` over `home` (a test's `tmp_path`), with every required field.

    `home` IS the routines home, so a module that writes under `.control/` writes where the
    test reads. The routine lives at `home/<slug>` (`routine_dir` names another) and its run
    dir at `<routine_dir>/runs/<ts>`, both created. `fields` are further RunContext fields
    (`turn`, `depth`, `grants`, `goals`, …), passed through verbatim — so a test states what it
    is about and inherits the rest.

    `registry` is the one collaborator a test legitimately replaces: an endpoint double is how
    a model call is counted or scripted. Everything else answers from the real class.
    `routine_overrides` are further RoutineConfig fields (`machines`, `connections`,
    `permissions`, …) for a test whose subject is what the routine declares.
    """
    server = server if server is not None else server_config(routines_home=home)
    routine_dir = Path(routine_dir) if routine_dir is not None else Path(home) / slug
    run_dir = routine_dir / "runs" / run_ts
    run_dir.mkdir(parents=True, exist_ok=True)
    routine = RoutineConfig(slug=slug, dir=routine_dir, name=f"Test {slug}",
                            models=dict(models or {}), **(routine_overrides or {}))
    return RunContext(routine=routine, server=server,
                      registry=registry if registry is not None else EndpointRegistry(server),
                      run_ts=run_ts, run_dir=run_dir,
                      transcript=Transcript(run_dir / "transcript.jsonl"),
                      budgets=Budgets.from_config(routine.budgets), **fields)
