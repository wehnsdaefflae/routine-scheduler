"""The whole-library lint verdict, recomputed once per CHANGE instead of once per request."""

from __future__ import annotations

from pathlib import Path

from rsched.core import memo
from rsched.library import patterns, playbooks, repo
from rsched.reminders import curated

from .library import lint_all


def library_problems(libraries_home: Path) -> dict[str, list[str]]:
    """`lint_all`: path-relative name → problems, for every document. Shared between callers,
    which treat it as IMMUTABLE.
    """
    return memo.memoized_shared(f"library-lint:{libraries_home}", _sources(libraries_home),
                                lambda: lint_all(libraries_home))


def _sources(home: Path) -> list[Path]:
    """Every file `lint_all` reads, so an edit to any kind invalidates the verdict for all of
    them. A kind `lint_all` learns to walk joins this list, or its edits go unseen.
    """
    return [*memo.tree_paths(repo.workflows_dir(home), "*.py"),
            *memo.tree_paths(repo.rules_dir(home), "*.md"),
            *memo.tree_paths(repo.permissions_dir(home), "*.md"),
            *memo.tree_paths(curated.reminders_home(home), "*.json"),
            *memo.tree_paths(playbooks.playbooks_dir(home), "*/MAIN.md"),
            *memo.tree_paths(patterns.home(home), "*.yaml")]
