"""The VERSIONS of a routine's recipe — main.md, stages/ and tuning.yaml — in its git history:
the current one, the series, and rolling one back.

A version is the last commit that touched a recipe file, never the repo's HEAD, which every
run's autocommit moves. Edits nobody committed are snapshotted into a recipe-only commit first,
so a run's recorded version is always what was on disk. Nothing here touches `routine.yaml` or
`state/`: the config is the person's and the state is the runs'.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from rsched.git import libgit
from rsched.permissions.capabilities import RECIPE_PREFIXES

#: The recipe set as git pathspecs.
RECIPE_PATHSPECS: tuple[str, ...] = tuple(p.rstrip("/") for p in RECIPE_PREFIXES)


class RecipeError(Exception):
    """A revert that cannot be honored; the message says why."""


def _recipe_paths_dirty(routine_dir: Path) -> bool:
    r = libgit.git(routine_dir, "status", "--porcelain", "--", *RECIPE_PATHSPECS)
    return r.returncode == 0 and bool(r.stdout.strip())


def _matchable_specs(routine_dir: Path) -> list[str]:
    """The pathspecs git add/commit/checkout may name: those in the worktree or known to HEAD.
    They fail on an unmatched one, and a routine without stages/ or tuning.yaml is normal.
    """
    return [spec for spec in RECIPE_PATHSPECS
            if (routine_dir / spec).exists()
            or libgit.git(routine_dir, "cat-file", "-e", f"HEAD:{spec}").returncode == 0]


def current_recipe_commit(routine_dir: Path, *, routines_home: Path | None) -> str | None:
    """The full hash of the current recipe version, snapshotting uncommitted recipe edits first.

    None when there is no answer: no git (a conversation), no recipe commit yet, a git failure,
    or a snapshot that did not land — never the older version the run would be misattributed to.
    A failed snapshot is filed in `routines_home`'s health stream; it never blocks a run start.
    """
    if not (routine_dir / ".git").is_dir():
        return None
    try:
        specs = _matchable_specs(routine_dir) if _recipe_paths_dirty(routine_dir) else []
        # `only` keeps the snapshot recipe-only, whatever another writer has staged
        if specs and libgit.commit(routine_dir, "recipe: pre-run snapshot",
                                   routines_home=routines_home, paths=specs, only=True).failed:
            return None
        r = libgit.git(routine_dir, "log", "-1", "--format=%H", "--", *RECIPE_PATHSPECS)
    except (OSError, subprocess.TimeoutExpired):
        return None
    commit = r.stdout.strip()
    return commit if r.returncode == 0 and commit else None


def recipe_log(routine_dir: Path, limit: int = 50) -> list[dict]:
    """The recipe versions, newest first, as `{commit (full), short, date (ISO), subject}`.
    Empty for a dir without git history.
    """
    if not (routine_dir / ".git").is_dir():
        return []
    try:
        r = libgit.git(routine_dir, "log", f"-{limit}", "--format=%H%x09%h%x09%cI%x09%s",
                       "--", *RECIPE_PATHSPECS)
    except (OSError, subprocess.TimeoutExpired):
        return []
    out = []
    for line in r.stdout.splitlines():
        parts = line.split("\t", 3)
        if len(parts) == 4:
            out.append({"commit": parts[0], "short": parts[1],
                        "date": parts[2], "subject": parts[3]})
    return out


def revert_recipe(routine_dir: Path, commit: str, *, routines_home: Path | None) -> dict:
    """Restore the recipe files to their state just BEFORE `commit` and commit only them.

    Raises RecipeError when it cannot: no git, an unknown commit, one that touched no recipe
    file, the first commit, a repo git cannot write, or a commit that did not land.
    """
    if not (routine_dir / ".git").is_dir():
        raise RecipeError("this dir has no git history (conversations are unversioned)")
    ref = commit.strip()
    if not ref or any(c not in "0123456789abcdef" for c in ref.lower()):
        raise RecipeError(f"not a commit hash: {commit!r}")
    try:
        if libgit.git(routine_dir, "cat-file", "-e", f"{ref}^{{commit}}").returncode != 0:
            raise RecipeError(f"unknown commit {ref!r}")
        touched = libgit.git(routine_dir, "show", "--name-only", "--format=", ref,
                             "--", *RECIPE_PATHSPECS)
        if not touched.stdout.strip():
            raise RecipeError(f"commit {ref!r} touched no recipe file — nothing to revert")
        parent = libgit.git(routine_dir, "rev-parse", "--short", f"{ref}^")
        if parent.returncode != 0:
            raise RecipeError(f"commit {ref!r} is the first commit — no version before it")
        # Remove what exists now, so files the reverted change ADDED disappear, then check out
        # the parent's copies; a path the parent lacks fails its checkout and stays removed. One
        # writer throughout, so no other commit lands mid-restore — and a lock that must stay
        # refuses here, or every step would fail and read as "already matches".
        with libgit.writing(routine_dir, routines_home=routines_home) as writer:
            if writer.blocking is not None:
                raise RecipeError(f"git cannot write this routine's repo: the index lock "
                                  f"{writer.blocking.describe()} is in the way ({writer.kept})")
            libgit.git(routine_dir, "rm", "-rq", "--ignore-unmatch", "--", *RECIPE_PATHSPECS)
            for spec in RECIPE_PATHSPECS:
                libgit.git(routine_dir, "checkout", f"{ref}^", "--", spec)
            # HEAD still names a file the revert deletes, so its deletion is committed too
            specs = _matchable_specs(routine_dir)
            msg = f"recipe: revert to pre-{parent.stdout.strip() or ref[:9]} (web)"
            landed = writer.commit(msg, paths=specs, only=True, stage=False)
            if landed.status != "committed":
                # nothing to commit, or a commit that did not land: back to HEAD either way
                libgit.git(routine_dir, "checkout", "HEAD", "--", *specs)
                raise RecipeError(
                    f"the revert did not land: {landed.describe()}" if landed.failed
                    else "the recipe already matches the state before that commit")
            new = libgit.git(routine_dir, "log", "-1", "--format=%H", "--", *RECIPE_PATHSPECS)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RecipeError(f"git failed: {exc}") from exc
    return {"reverted": ref, "restored_from": f"{ref}^",
            "new_commit": new.stdout.strip() or None}
