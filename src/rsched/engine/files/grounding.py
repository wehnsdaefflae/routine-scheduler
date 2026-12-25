"""GROUNDING — a path outside the routine's own dir is destroyed only after the run LOOKED at it.

Overwriting, deleting and moving share one rule: the path must be in `RunContext.seen_paths`.
The own dir is exempt, state cleanup being a routine's normal mode. A shell `ls` does not count:
the engine sees only what its own actions returned.

A REFUSED read is a look: a binary or oversized file's size is all read_file can tell about it.
The refusal has to SAY that it counted, or it reads as a dead end.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from rsched.engine.loop.run_context import RunContext

#: Tail of a read refusal that nevertheless grounded the path: what the caller still earned.
REFUSAL_GROUNDS = ("; the size is all read_file can tell you about it, and this look is "
                   "recorded — a move, delete or overwrite of this path is now allowed")

#: How a run reaches the state either refusal below demands.
WHAT_COUNTS = ("read_file it first (a directory reads as its listing; for a binary or oversized "
               "file the REFUSAL itself counts, since its size is all read_file can tell you)")

OVERWRITE_REFUSAL = ("this OVERWRITES an existing file this run has never read — " + WHAT_COUNTS
                     + ", then overwrite knowingly; or use edit_file with a verbatim anchor "
                     "for a targeted change")


def destruction_refusal(what: str) -> str:
    """Why a delete or a move of an unseen path is refused; `what` is its verb ("deletes")."""
    return (f"this {what} a path outside the routine's own dir that this run has never read — "
            + WHAT_COUNTS + ", then remove it knowingly, so a stray call cannot destroy "
            "something sight-unseen")


def _unseen(ctx: RunContext, path: Path) -> bool:
    return (not path.is_relative_to(ctx.routine.dir.resolve())
            and str(path) not in ctx.seen_paths)


def unseen_overwrite(ctx: RunContext, path: Path) -> str | None:
    """The refusal when replacing the file at `path` wholesale would be sight-unseen."""
    return OVERWRITE_REFUSAL if path.is_file() and _unseen(ctx, path) else None


def unseen_removal(ctx: RunContext, path: Path, what: str) -> str | None:
    """The refusal when deleting or relocating `path` would be sight-unseen. A symbolic link is
    exempt: only the link itself goes.
    """
    return destruction_refusal(what) if not path.is_symlink() and _unseen(ctx, path) else None
