"""Create a routine directory: its recipe, its `routine.yaml` following a settings pattern, its
own git repo, and what the person still has to accept.

Everything slow or refusable happens before the directory exists, since a half-made skeleton
in the routines home reads as a broken routine.
"""

from __future__ import annotations

from pathlib import Path

from rsched.config import (
    DEFAULT_BUDGETS,
    DEFAULT_DELIBERATION,
    DEFAULT_PERMISSIONS,
    DEFAULT_RULES,
    DELIBERATION_LEVELS,
    ServerConfig,
    write_tuning,
)
from rsched.config.outcome import OutcomeConfig
from rsched.config.timezone import default_tz, known_tz
from rsched.core.ids import is_slug, now_iso
from rsched.core.paths import atomic_write_yaml
from rsched.git import libgit
from rsched.health.log import log_health_event
from rsched.library import docs
from rsched.library import patterns as pattern_files
from rsched.library.workflows import read_workflow
from rsched.permissions.capabilities import capabilities_for, floor_capabilities
from rsched.permissions.declarations import read_library_requires
from rsched.runs import finishline
from rsched.settings import fields, patterns, recommend

from . import outcome_stub, uncensored_default
from .decompose import decompose
from .recipe import Recipe, write_recipe

# What a run leaves in its directory that is never the routine's history: mnt/ is transient
# remote-machine mounts; .util_outputs/ and .doc_cache/ hold whatever a util printed or a
# document said, engine-owned and pruned; .exchange/ is what the engine and a command hand over.
GITIGNORE = "runs/\ninbox/\nquestions/\nmnt/\n.util_outputs/\n.doc_cache/\n.exchange/\n"


# The parameter list IS routine creation's config surface (the creation conversation, an
# accepted proposal and the CLI fill it); bundling it into an object would only relocate it.
def scaffold(server: ServerConfig, *, slug: str, name: str, instruction: str,  # noqa: PLR0913
             workflow_slug: str, cron: str = "", tz: str = "", description: str = "",
             fs_read_roots: list[str] | None = None,
             fs_write_roots: list[str] | None = None, tags: list[str] | None = None,
             pattern: str = "", done_when: list[str] | None = None,
             finish_line: list[str] | None = None,
             setup: list[str] | None = None, never: list[str] | None = None,
             outcome: OutcomeConfig | None = None) -> Path:
    """Create ~/routines/<slug> and return it; ValueError refuses a request before anything is
    written.

    The routine is saved with the values of its settings pattern (`pattern`, or the
    recommender's choice for `workflow_slug`). What is specific to it becomes PENDING changes
    on its page: `setup` (the person's answers to the pattern's questions), `finish_line` (in
    `finishline.from_words`' form) and whatever the recommender finds. A `cron`, roots and tags
    the caller gives are decisions, written as given.

    `instruction` is the compile seed: it is decomposed into the recipe and not kept.
    `done_when` and `never` become the recipe's sections of those names. `outcome` is written
    as declared, with the stub script that measures it. An empty `tz` is the server's zone.
    """
    if not is_slug(slug):
        raise ValueError(f"slug {slug!r} is not kebab-case")
    if pattern and pattern_files.document(server.libraries_home, pattern) is None:
        held = ", ".join(pattern_files.documents(server.libraries_home))
        raise ValueError(f"pattern {pattern!r} is not a settings pattern this library holds — "
                         f"it holds: {held or '(none)'}")
    tz = known_tz(tz) if tz else default_tz()
    routine_dir = server.routines_home / slug
    if routine_dir.exists():
        raise ValueError(f"routine dir {routine_dir} already exists")
    try:
        meta, _ = read_workflow(server.libraries_home, workflow_slug)
    except FileNotFoundError as exc:
        raise ValueError(f"workflow {workflow_slug!r} not found in the library") from exc
    permissions, capabilities = _held_permissions(server)

    recipe = decompose(server, workflow_slug, instruction, done_when=done_when, never=never,
                       outcome=outcome)
    pattern = pattern or recommend.choose(server, workflow=workflow_slug, name=name,
                                          task=instruction)
    settings = (patterns.read(server.libraries_home, pattern) or {}).get("settings") or {}
    if not settings:
        pattern = ""        # nothing was followed, so nothing is named
    schedule = {"cron": cron, "tz": tz}
    cfg = {
        "name": name,
        "slug": slug,
        "description": (description or "").strip() or name,
        "enabled": True,
        **({"tags": list(tags)} if tags else {}),
        "schedule": schedule,
        "workflow": {"library_slug": workflow_slug, "library_commit": recipe.source["commit"]},
        "permissions": permissions,
        "rules": _held_rules(server, meta),
        **({"capabilities": capabilities} if capabilities else {}),
        **({"outcome": outcome.model_dump()} if outcome else {}),
        "budgets": dict(DEFAULT_BUDGETS),
        "retention": {"keep_runs": 30},
        # the pattern's values over the defaults, and the caller's own over the pattern's
        **({"pattern": pattern} if pattern else {}),
        **fields.routine_yaml(settings, tz=tz),
        **({"schedule": schedule} if cron else {}),
        **({"tags": list(tags)} if tags else {}),
        **({"fs_read_roots": [fields.tilde(p) for p in fs_read_roots]} if fs_read_roots else {}),
        **({"fs_write_roots": [fields.tilde(p) for p in fs_write_roots]}
           if fs_write_roots else {}),
    }
    if models := uncensored_default.with_uncensored(cfg.get("models") or {}, server):
        cfg["models"] = models

    for sub in ("state", "stages", "inbox"):
        (routine_dir / sub).mkdir(parents=True)
    write_recipe(routine_dir, recipe, name=name, slug=slug)
    (routine_dir / "LEDGER.md").write_text(_ledger(name, recipe), encoding="utf-8")
    if recipe.degraded:
        log_health_event(server.routines_home, "wizard_build_degraded",
                         routine=slug, run_id="", detail=recipe.degraded)
    (routine_dir / ".gitignore").write_text(GITIGNORE, encoding="utf-8")
    if outcome:
        outcome_stub.write(routine_dir, outcome)
    atomic_write_yaml(routine_dir / "routine.yaml", cfg)
    # the pattern's own finish line; the one the PERSON described is proposed below
    fields.write_finish_line(routine_dir, settings, now=now_iso())
    level = fields.deliberation(settings)
    write_tuning(routine_dir, {"deliberation": level if level in DELIBERATION_LEVELS
                               else DEFAULT_DELIBERATION})
    libgit.init_repo(routine_dir, first_commit=f"scaffold {slug} from workflow {workflow_slug}")

    context = "\n".join([instruction,
                         *(f"Settled while designing it: {line}" for line in setup or []),
                         *(f"A finished run delivers: {line}" for line in done_when or []),
                         *(f"A run must never: {line}" for line in never or [])])
    recommend.at_creation(server, slug=slug, pattern_slug=pattern, context=context,
                          finish_line=finishline.from_words(list(finish_line or [])))
    return routine_dir


def _held_rules(server: ServerConfig, workflow_meta: dict) -> list[str]:
    """The rules a routine holds before its pattern's replace them: the defaults and those the
    workflow suggests, less any the library lacks.
    """
    available = set(docs.slugs(server.rules_home))
    wanted = dict.fromkeys([*DEFAULT_RULES, *(workflow_meta.get("includes") or [])])
    return [rule for rule in wanted if rule in available]


def _held_permissions(server: ServerConfig) -> tuple[list[str], dict]:
    """The default permissions the library holds, and the capabilities they require: exactly
    those, by the raise-then-floor every later save applies. Empty lists are left out.
    """
    available = set(docs.slugs(server.permissions_home))
    held = [p for p in DEFAULT_PERMISSIONS if p in available]
    requires = read_library_requires(server.permissions_home)
    capabilities = floor_capabilities(held, requires, capabilities_for(held, requires))
    return held, {key: value for key, value in capabilities.items() if value}


def _ledger(name: str, recipe: Recipe) -> str:
    """LEDGER.md as it starts: a title, since its entries are the engine's, and for a degraded
    build what is missing and why.
    """
    title = f"# LEDGER — {name}\n\n"
    if not recipe.degraded:
        return title
    return title + (
        "⚠ scaffolded without generated stages: the stage-generator was "
        "unreachable at creation (usually a transient model outage — quota/rate "
        "limit), so main.md is the verbatim workflow pattern and stages/ is empty. "
        "The routine is fully functional and runs on the pattern as-is; for tailored "
        "stages, re-create it when models are available (or ask a run to draft the "
        f"stage modules).\nCause: {recipe.degraded}\n")
