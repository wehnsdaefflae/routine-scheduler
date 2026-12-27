"""What a finished run's durable record says about HOW it was made and HOW it went.

A routine's input changes from run to run, so what stays comparable is the PROCESS. Every
depth-0 run records, beside its usage, a `fingerprint` — everything that can change its
behaviour, each a short stable value, so a CHANGE is a boundary between consecutive runs whose
fingerprints differ — and its `quality`, the run's own counts read as rates against its peers
(measures/changes/effects.py). Both are RUN-cumulative: the newest leg's values stand.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from rsched import __version__
from rsched.config import RoutineConfig
from rsched.measures import frictions

from . import accounting, rungs

if TYPE_CHECKING:
    from rsched.config.models import ModelRef
    from rsched.engine.loop.run_context import RunContext

#: Every RoutineConfig field is in exactly one of these two sets
#: (tests/engine/finish/test_runrecord.py fails on a field in neither, so a new field is DECIDED,
#: never hashed by default). BEHAVIOUR is what a run may use and how far it may go — the config hash
#: covers these and nothing else.
BEHAVIOUR = frozenset({"models", "efforts", "connections", "machines", "root_check", "grants",
                       "budgets", "permissions", "shared_reminders", "capabilities",
                       "fs_read_roots", "fs_write_roots", "ladder", "chain_actions",
                       "screen_claims",
                       # `charts` adds the prompt line teaching the live-artifact form, so it
                       # changes what a run is told it may produce — a capability-shaped fact,
                       # not identity or schedule. Rendering is unconditional either way.
                       "charts"})
#: What does not change what a run DOES: identity, WHEN it runs, retention, `improve`, and what
#: the fingerprint measures separately (`deliberation`, `rules` by text, `tuning` as recipe).
#: `outcome` measures a run and changes nothing it may do; `parent` and `lineage` are a
#: conversation's provenance, so a fork does not read as a behaviour change.
NOT_BEHAVIOUR = frozenset({"slug", "dir", "name", "description", "tags", "kind",
                           "owner", "workflow_slug", "workflow_commit", "playbook_slug",
                           "pattern", "enabled", "cron", "tz", "triggers", "run_gate",
                           "keep_runs", "improve", "deliberation", "rules", "tuning", "outcome",
                           "parent", "lineage"})


def short_hash(text: str) -> str:
    """The one hash every fingerprint component is written in."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:10]


def config_hash(cfg: RoutineConfig) -> str:
    """A short hash of the routine's BEHAVIOUR fields (models, grants, budgets, permissions,
    capabilities, roots, …) — what an accepted pending change moves.

    Hashed from `model_dump(mode="json")` and nothing else: any other rendering of the same
    config would hash differently and read as a behaviour change on the Changes page.
    """
    kept = {k: v for k, v in cfg.model_dump(mode="json").items() if k in BEHAVIOUR}
    return short_hash(json.dumps(kept, sort_keys=True, default=str))


def rule_hashes(rules_home: Path, slugs: list[str]) -> dict[str, str]:
    """`{slug: short hash of its text}` for every held rule; "" for one that is MISSING — a
    rule revision reaches every holder without moving any recipe, so this is what dates it.

    `rules_home` is required: a missing home is not a missing rule. A defaulted home would
    return "" for EVERY held rule — the value `measures/changes/keys.py` reads as "this rule
    was revised" — so it must raise where the home went missing instead.
    """
    out = {}
    for slug in slugs:
        try:
            text = (rules_home / f"{slug}.md").read_text(encoding="utf-8")
            out[slug] = short_hash(text)
        except OSError:
            out[slug] = ""
    return out


def fingerprint(ctx: RunContext, orch_ref: ModelRef) -> dict[str, Any]:
    """Everything that can change this run's behaviour, each as a short stable value."""
    return {
        "engine": __version__,
        "model": orch_ref.name or f"{orch_ref.endpoint}/{orch_ref.model}",
        "model_id": f"{orch_ref.endpoint}/{orch_ref.model}",
        "effort": orch_ref.effort or "",
        "deliberation": str(ctx.deliberation or ""),
        "config": config_hash(ctx.routine),
        "rules": rule_hashes(ctx.server.rules_home, list(ctx.routine.rules)),
    }


def accounting_counts(entries: object) -> dict[str, int]:
    """A finish accounting's Done-when lines and goals (`d<n>`, `b<n>`) by verdict."""
    verdicts = accounting.parse(entries)
    lines = [v for i, (v, _note) in verdicts.items() if i[0] in "db"]
    return {"owed": len(lines), "met": lines.count("met"), "unmet": lines.count("unmet"),
            "not_due": lines.count("not due")}


def quality(ctx: RunContext) -> dict[str, Any]:
    """The run's own counts, read as rates against its peers."""
    usage = ctx.usage_total()
    found = frictions.of_run(ctx.run_dir, rungs.RUNG_KEYS)
    return {
        **accounting_counts(ctx.accounting),
        "stages_skipped": len(ctx.stage_coverage().get("skipped") or []),
        "challenged": ctx.claims_challenged,
        "disputed": ctx.claims_disputed,
        "holds": ctx.holds,
        "schema_retries": ctx.schema_retries,
        "interventions": ctx.interventions,
        "elapsed_s": int(ctx.elapsed_total_s()),
        "cache_read": int(usage.get("cached_in") or 0),
        "cache_write": int(usage.get("cache_write") or 0),
        # what went wrong, by signature — absent (unknown) when no transcript could be read
        **({"frictions": found} if found is not None else {}),
        # what the always-on prompt weighed, section by section (composer.system_sections)
        **({"prompt_chars": dict(ctx.prompt_chars)} if ctx.prompt_chars else {}),
        # its landed actions by task/process/friction and the `process_share` — the fleet
        # invariant's input (measures/overhead.py); absent (unknown) with no transcript to read
        **({"overhead": dict(ctx.overhead)} if ctx.overhead else {}),
        # what the post-run review leg did, when it ran (engine/finish/reviewleg.py)
        **({"review": dict(ctx.review)} if ctx.review else {}),
    }
