"""What is RECORDED once a root run's loop has returned: its measures, its usage row and the
health events a finished run can earn.

Read after the fact by Stats and the nightly audit, never by the run itself. The usage row is
written for every leg; a narrow revise leg did no task, so the outcome reading and the per-run
judgements stay the proposing leg's. Telemetry here must never break a run.
"""

from __future__ import annotations

import logging

from rsched.endpoints import cache_read_share
from rsched.engine import overhead
from rsched.engine.finish import outcome, recipeproposal, runrecord
from rsched.fleet.incarnations import live_runs, resolver
from rsched.health.log import log_health_event
from rsched.library.repo import head_commit
from rsched.measures import overhead_alarm
from rsched.measures.regression import recent_trend
from rsched.measures.trend_attribution import attribute, event_payload
from rsched.runs.usage_stream import REVISE_LEG, log_workflow_usage, usage_records

from .run_context import RunContext

log = logging.getLogger("rsched.runtime")

# A run must carry enough cache traffic for the ratio to mean anything; the floor sits where
# the states are unambiguous (a working loop reads many tokens per token written, a broken
# one under 1).
CACHE_SHARE_FLOOR = 0.5
CACHE_SHARE_MIN_TOKENS = 200_000


def record(ctx: RunContext, status: str, *, workflow_slug: str, orch_ref,
           revise_leg: bool) -> None:
    """Book one finished leg: measures into status.json, the usage row, then the judgements
    that read it.
    """
    slug = ctx.routine.slug
    home = ctx.server.routines_home
    if not revise_leg:
        # the routine's outcome measures and the run's process overhead, recorded beside what
        # the run cost
        ctx.outcome_measures = outcome.measure(ctx)
        ctx.overhead = overhead.of_run(ctx.run_dir, ctx.routine.dir)
        if ctx.outcome_measures is not None or ctx.overhead is not None:
            ctx.write_status()
    log_workflow_usage(home, routine=slug, run_id=ctx.run_id,
                       workflow=workflow_slug, depth=0, status=status,
                       turns=ctx.turn, usage=ctx.usage, referrals=ctx.referrals,
                       recipe_commit=ctx.recipe_commit,
                       # a rule revision moves no recipe commit, so date it here
                       library_commit=head_commit(ctx.server.libraries_home),
                       utils=ctx.util_stats,
                       asks_deferred=ctx.asks_deferred,
                       compression=ctx.compression_stats,
                       # what made the run and how it went (engine/finish/runrecord.py)
                       fingerprint=runrecord.fingerprint(ctx, orch_ref),
                       quality=runrecord.quality(ctx), outcome=ctx.outcome_measures,
                       leg=REVISE_LEG if revise_leg else "")
    if revise_leg:
        return
    _log_cache_health(ctx, slug)
    # the routine's process-overhead invariant, read over the row that just landed — for a
    # run with a recipe of its own, the one thing the remedy revises (not a conversation)
    if recipeproposal.asks_for_revisions(ctx):
        overhead_alarm.file_if_high(home, slug, ctx.run_id, ctx.routine.dir)
    # The cost-trend flag is a per-RUN judgement, so it belongs here; the fleet-wide util-stats
    # snapshot is the daemon's.
    try:
        _log_cost_trend(ctx, slug)
    except Exception:  # stats telemetry must never break a run — but leave a breadcrumb
        log.warning("run-end telemetry failed (cost trend)", exc_info=True)


def _log_cache_health(ctx: RunContext, slug: str) -> None:
    """Emit `cache_read_degraded` when a finished run re-wrote its prompt instead of
    re-reading it. Volume hides this: the run's token count FALLS while its bill rises, so
    nothing else in the record reads as wrong.
    """
    usage = ctx.usage_total()      # the reported figure: this leg plus any earlier ones
    share = cache_read_share(usage)
    reads = int(usage.get("cached_in") or 0)
    writes = int(usage.get("cache_write") or 0)
    if share is None or reads + writes < CACHE_SHARE_MIN_TOKENS or share >= CACHE_SHARE_FLOOR:
        return
    log_health_event(
        ctx.server.routines_home, "cache_read_degraded", routine=slug, run_id=ctx.run_id,
        detail=(f"prompt-cache read share {share:.0%} over {ctx.turn} turns "
                f"({reads:,} read / {writes:,} written) — the prefix is being re-written "
                f"rather than re-read; check the transport for {ctx.main_model}"),
        cache_read_share=round(share, 4), cache_read_tokens=reads,
        cache_write_tokens=writes)


def _log_cost_trend(ctx: RunContext, slug: str) -> None:
    """Emit `cost_trend_degraded` when this routine's last runs are clearly worse than the
    ones before them — the routine page's thresholds, keyed on TIME — and only after the fleet
    has said WHOSE regression it is.

    Time-keyed because the costliest regressions (a library RULE revision) move no recipe, so
    the version-keyed flag cannot see them. The same window is first read across the fleet
    (`measures/trend_attribution.py`): a host-wide condition carries no routine, an isolated
    regression is still named. Called after this run's own usage record is written, so the
    flag includes it.
    """
    home = ctx.server.routines_home
    fleet = [rec for rec in usage_records(home) if not rec.get("depth")]
    records = live_runs(home, fleet, slug)
    trend = recent_trend(records)
    if not trend.get("flagged"):
        return
    att = attribute(fleet, records, slug, name_of=resolver(home), window=trend["window"])
    routine, detail, fields = event_payload(slug, trend, att)
    log_health_event(home, "cost_trend_degraded", routine=routine, run_id=ctx.run_id,
                     detail=detail, **fields)
