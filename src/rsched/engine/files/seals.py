"""The SEALS on a file action's RESOLVED path — what no run may read, write or remove.

`read_gate` and `write_gate` are what every file handler asks. WHAT is sealed, and the words, are
`rsched/sandbox/sealtable.py`'s; here a path is matched against that table in every routine dir
the run can reach (`permissions/reach.py`), because a child's roots extend its parent's tree.
The lexical checks on the path as written (`GrantPolicy.deny`, `engine/actions/validate.py`) are an
early correction, which a traversal or an absolute path walks past; this is the seal itself.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from rsched.core.bounded import within_seconds
from rsched.permissions import rundepth
from rsched.permissions.grantpolicy import is_recipe_path
from rsched.permissions.reach import routine_dirs
from rsched.runs.recipients import note_refusal
from rsched.sandbox import sealtable

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from rsched.engine.loop.run_context import RunContext

#: The rows a READ meets, and the two halves of the write gate's precedence.
_READ = tuple(s for s in sealtable.SEALS if s.reads)
_BEFORE_REMOVAL = tuple(s for s in sealtable.SEALS if s.precedes_removal)
_AFTER_REMOVAL = tuple(s for s in sealtable.SEALS if not s.precedes_removal)

#: Seconds the search of a tree for a sealed file may take before the removal is refused.
HOLDS_S = 60.0

#: What removing a routine dir itself is told — the one removal refusal that is not a row.
OWN_DIR_REFUSAL = ("this would remove a routine's own directory, and its config, recipe, "
                   "memory and run history with it — remove what is inside it instead")


def read_gate(ctx: RunContext, resolved: Path) -> str | None:
    """Why this run may not READ `resolved`, or None: a sealed store that has its own actions,
    or a previous run outside the run-history depth.
    """
    return _refusal(ctx, resolved, _READ) or rundepth.read_gate(ctx, resolved)


def write_gate(ctx: RunContext, resolved: Path, *, creates: bool = True) -> str | None:
    """Why this run may not write, create or remove `resolved`, or None.

    `creates` is False for a path the action only REMOVES (delete, a move's source). Such a path
    answers for what it would take WITH it; it is not asked whether anyone would read it, since
    clearing a stranded shared-store note is the repair, not the defect.
    """
    return (_refusal(ctx, resolved, _BEFORE_REMOVAL, creates=creates)
            or (note_refusal(ctx.server, resolved) if creates
                else _removal_refusal(ctx, resolved))
            or _refusal(ctx, resolved, _AFTER_REMOVAL, creates=creates))


def _applies(seal: sealtable.Seal, ctx: RunContext) -> bool:
    """Is this row sealed for THIS run? The recipe-authoring permission lifts the recipe's."""
    if seal.recipe:
        return ctx.grants is not None and not ctx.grants.recipe_unlocked
    return True


def _within(resolved: Path, sealed: Path) -> bool:
    """Is the action path at or beneath `sealed`, taken at its own place or at what it resolves
    to? An action path is resolved wholly, or up to its final entry for a delete or a move, so
    a sealed path that is itself a link is met at its target by one and in place by the other.
    """
    return resolved.is_relative_to(sealed) or resolved.is_relative_to(sealed.resolve())


def _holds(resolved: Path, name: str) -> bool:
    """Is there a `name` file anywhere in this tree? Removing the tree removes that file too. A tree
    that cannot be searched in HOLDS_S raises TimeoutError, an OSError the action refuses on: what
    was not looked at is not known to be free.
    """
    if not resolved.is_dir() or resolved.is_symlink():
        return False

    def search(expired: Callable[[], bool]) -> bool | None:
        for _root, _dirs, files in os.walk(resolved):
            if name in files:
                return True
            if expired():
                return None
        return False

    held = within_seconds(HOLDS_S, search)
    if held is None:
        raise TimeoutError(f"{resolved} is too large or too slow to search for files no run may "
                           "remove, so it is not removed whole — remove what is inside it in parts")
    return held


def _hit(seal: sealtable.Seal, resolved: Path, dirs: list[Path], *,
         creates: bool) -> str | None:
    """The path, relative to the routine dir it was met in, when `resolved` falls under `seal`
    — else None.
    """
    if seal.by_name:
        held = resolved.name == seal.name or (not creates and _holds(resolved, seal.name))
        return resolved.name if held else None
    if seal.recipe:
        return next((rel for d in dirs if resolved.is_relative_to(d)
                     and is_recipe_path(rel := str(resolved.relative_to(d)))), None)
    workspace = dirs[-2] if len(dirs) > 1 else None     # the top-most child workspace
    for d in dirs:
        at = d / seal.name
        if seal.exact:
            if resolved in (at, at.resolve()):
                return seal.name
            continue
        if _within(resolved, at):
            if (seal.child_workspace_exempt and d == dirs[-1] and workspace is not None
                    and resolved.is_relative_to(workspace)):
                continue
            return seal.name
        if seal.nested:
            # an open job's memory actions resolve in its workspace, so every same-named entry
            # under the routine is the engine's alike
            for base in (d, d.resolve()):
                if resolved.is_relative_to(base) and seal.name in resolved.relative_to(base).parts:
                    return seal.name
    return None


def _refusal(ctx: RunContext, resolved: Path, rows: tuple[sealtable.Seal, ...], *,
             creates: bool = True) -> str | None:
    """The refusal of the first of `rows` that is sealed for this run and holds `resolved`."""
    dirs = routine_dirs(ctx)
    for seal in rows:
        if not _applies(seal, ctx):
            continue
        if (rel := _hit(seal, resolved, dirs, creates=creates)) is not None:
            g = ctx.grants
            route = "" if not seal.recipe or g is None else g.request_route(sealtable.RECIPE_ENTITY)
            return seal.worded(path=rel, route=route)
    return None


def _removal_refusal(ctx: RunContext, resolved: Path) -> str | None:
    """What a REMOVAL may not take with it. Every other seal asks whether a path lies INSIDE
    something sealed; a removal also takes everything inside the path, so neither a routine dir
    nor a directory holding a `removal` row of the table is ever removed whole.
    """
    for d in routine_dirs(ctx):
        if d.is_relative_to(resolved):
            return OWN_DIR_REFUSAL
        for seal in sealtable.SEALS:
            if seal.removal and _applies(seal, ctx) and (at := d / seal.name).exists() \
                    and at.is_relative_to(resolved):
                return f"this would remove {seal.name}: {seal.refusal}"
    return None
