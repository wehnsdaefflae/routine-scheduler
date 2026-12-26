"""How a routine's OWN directory is mounted in the jail: list-only, with each child a command may
read or write enumerated beneath it.

Landlock is an allow-list and a nested rule only ADDS rights, so a sealed child cannot be carved
out of a writable or readable parent: the parent is withheld and the permitted children are
mounted instead. What is sealed against writes is the top-level rows of `sealtable`, the table
the file-action gate reads too; which run directories stay readable is `rundepth`'s, the
predicate the read gate asks. One source per enforcer pair, so the two cannot drift.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

from rsched.permissions import rundepth

from . import sealtable

if TYPE_CHECKING:
    from .sandbox import SandboxPolicy


def sealed_names(*, recipe_unlocked: bool) -> tuple[str, ...]:
    """Every top-level name under a routine dir that the write gate refuses, sorted.
    `recipe_unlocked` is the routine's recipe-authoring permission, the one seal a permission
    lifts — so a routine that may edit its own recipe can do it through `shell` too.
    """
    return tuple(sorted(s.name for s in sealtable.jailed_seals(recipe_unlocked=recipe_unlocked)))


def recipe_unlocked_for(ctx) -> bool:
    """Does this run hold recipe-authoring? False for a context without grants (a run-less or
    synthetic one): a missing policy seals the recipe, and composing a jail never raises.
    """
    return ctx.grants is not None and ctx.grants.recipe_unlocked


def mount_own_dir(policy: SandboxPolicy, ro: list[str], rw: list[str], ls: list[str]) -> None:
    """Add `policy.own_dir`'s jail rules to `ro`/`rw`/`ls`, in place.

    The dir itself is LIST-ONLY, so a command can cd into it and list it. Readable beneath it:
    every child except `runs/`, the run directories the policy's depth permits, and the current
    run's own. Writable: every existing child the write gate does not seal, at its real path. A
    policy with no run behind it (the daemon's admission jail) has no depth to read and takes
    the closed default.
    """
    own = policy.own_dir
    if own is None:
        return
    scope = policy.run_depth or rundepth.default_scope(own)
    ls.append(str(own))
    ro += [str(c) for c in readable_children(own)]
    ro += [str(d) for d in rundepth.readable(scope)]
    if (current := rundepth.current_dir(scope)) is not None:
        ro.append(str(current))
    rw += [str(c) for c in writable_children(Path(os.path.realpath(own)),
                                             recipe_unlocked=policy.recipe_unlocked)]


def _children(own_dir: Path) -> list[Path]:
    """The existing entries of `own_dir`, sorted — [] for a dir that cannot be listed. Only an
    existing child can be mounted (a rule needs an inode), so a command creating a NEW top-level
    entry meets a bare kernel error; the file actions are where a new store is made. A symlink is
    left out: a rule on it would open its target, which no grant names.
    """
    try:
        return sorted(c for c in own_dir.iterdir() if not c.is_symlink())
    except OSError:
        return []


def readable_children(own_dir: Path) -> list[Path]:
    """`own_dir`'s children that stay wholly readable: everything except `runs/`, whose depth
    `rundepth` decides directory by directory.
    """
    return [c for c in _children(own_dir) if c.name != rundepth.RUNS_DIR]


def writable_children(own_dir: Path, *, recipe_unlocked: bool) -> list[Path]:
    """`own_dir`'s children a subprocess may write: everything that exists minus what
    `sealed_names` withholds. `own_dir` itself is never among them.
    """
    sealed = set(sealed_names(recipe_unlocked=recipe_unlocked))
    return [c for c in _children(own_dir) if c.name not in sealed]
