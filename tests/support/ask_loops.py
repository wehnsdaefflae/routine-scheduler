"""The least an `ask_user` handler reads of a loop, over a real run context, and the decision
records it leaves in the routine's pending dir."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from rsched.core.paths import read_json
from rsched.engine.loop.run_context import RunContext


def ask_loop(ctx: RunContext) -> SimpleNamespace:
    """A loop stand-in carrying `ctx` and an empty dialog table."""
    return SimpleNamespace(ctx=ctx, dialog_qids={})


def pending_records(routine_dir: Path) -> list[dict]:
    """Every open decision record of the routine, in file-name order."""
    return [read_json(p) for p in sorted((routine_dir / "questions" / "pending").glob("*.json"))]
