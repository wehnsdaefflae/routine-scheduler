"""A routine's recipe as it is born: `main.md` with its frontmatter, and the stage modules.

General rules are not part of it: a rule lives once in the library, and a routine records only
which slugs it holds.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from rsched.core.paths import atomic_write
from rsched.library.pyworkflow import dump_markdown, render_markdown
from rsched.library.repo import head_commit
from rsched.library.stages import STAGES_DIR
from rsched.library.workflows import read_workflow

#: Recipe files are the person's to read and edit, so they keep ordinary permission bits.
_FILE_MODE = 0o644


@dataclass(frozen=True)
class Recipe:
    """The content of a recipe, complete before anything is written."""

    main: str
    #: The pattern it was made from, `{slug, commit, version}`: `materialized_from` in main.md.
    source: dict
    #: The pattern's allowlist of action kinds, enforced by the engine; None means every kind.
    tools: list[str] | None = None
    #: Stage name to its markdown module.
    stages: dict[str, str] = field(default_factory=dict)
    #: Why no stages were generated and `main` is the verbatim pattern; "" when they were.
    degraded: str = ""


def pattern_source(home: Path, slug: str, meta: dict) -> dict:
    """The provenance a recipe carries: which pattern, at which library commit and version."""
    return {"slug": slug, "commit": head_commit(home), "version": meta.get("version", 0)}


def materialize(home: Path, slug: str) -> str:
    """The un-decomposed baseline: a main.md holding the whole pattern rendered to markdown,
    for the orchestrator to act out. What a child run gets.
    """
    meta, raw = read_workflow(home, slug)
    recipe = Recipe(main=render_markdown(raw, meta), source=pattern_source(home, slug, meta),
                    tools=meta.get("tools"))
    return _main_md(recipe, name=meta.get("name", slug), slug=meta.get("slug", slug))


def write_recipe(routine_dir: Path, recipe: Recipe, *, name: str, slug: str) -> None:
    """Write the stage modules, then main.md over the now-complete `stages/`."""
    stages_dir = routine_dir / STAGES_DIR
    stages_dir.mkdir(exist_ok=True)
    for stage, body in recipe.stages.items():
        atomic_write(stages_dir / f"{stage}.md", body.rstrip() + "\n", mode=_FILE_MODE)
    atomic_write(routine_dir / "main.md", _main_md(recipe, name=name, slug=slug),
                 mode=_FILE_MODE)


def _main_md(recipe: Recipe, *, name: str, slug: str) -> str:
    """The engine reads back `materialized_from` and `tools`; `name` and `slug` identify the
    file to the person editing it. Nothing else belongs here: it would be a second copy of a
    fact `stages/` or routine.yaml owns.
    """
    meta = {"name": name, "slug": slug, "materialized_from": recipe.source}
    if recipe.tools is not None:
        meta["tools"] = recipe.tools
    return dump_markdown(meta, recipe.main)
