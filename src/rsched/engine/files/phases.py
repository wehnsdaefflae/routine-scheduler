"""What a file action says about the run's PHASE — tracked with no cooperation from the recipe.

Two independent signs, both read by the stage-coverage check: reading a stage module enters that
phase, and writing `state/phase.json` records one the run routed to without re-reading its
module. Deciding whether a recorded name is a real stage is that check's job, never this one's.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rsched.core.paths import read_json
from rsched.library.stages import STAGES_DIR

if TYPE_CHECKING:
    from pathlib import Path

    from rsched.engine.loop.run_context import RunContext


def note_read(ctx: RunContext, path: Path) -> None:
    """A read of the routine's own `stages/<name>.md` makes `<name>` the current phase and adds
    it to the path taken.
    """
    if (path.suffix != ".md" or path.parent.name != STAGES_DIR
            or path.parent.parent != ctx.routine.dir.resolve()):
        return
    ctx.phase = path.stem
    if path.stem not in ctx.phases_entered:
        ctx.phases_entered.append(path.stem)


def note_written(ctx: RunContext, path: Path) -> None:
    """A write of the routine's own `state/phase.json` records the phase it names. A malformed
    cursor records nothing: it is no evidence, and a write never fails over its content.
    """
    if path.name != "phase.json" or path.parent != ctx.routine.dir.resolve() / "state":
        return
    data = read_json(path)
    phase = data.get("phase") if isinstance(data, dict) else None
    if isinstance(phase, str) and phase and phase not in ctx.phases_recorded:
        ctx.phases_recorded.append(phase)
