"""Top-level run entry: load the routine, make sure its workflow is materialized into
main.md, wire the transcript, and drive one EngineLoop to completion.

The daemon (via `rsched engine-run`) and `rsched run-once` enter here. A routine is
self-contained at run time — nothing is read from the workflow library; the recipe was
decomposed into the routine's own main.md + stages/ at creation (or here, on first run,
for routines created as workflow + instruction only).
"""

from __future__ import annotations

import logging
from pathlib import Path

import frontmatter
import yaml

from rsched.config import ServerConfig, load_routine
from rsched.core.ids import run_ts as make_run_ts
from rsched.endpoints import EndpointRegistry
from rsched.engine.budgets.budgets_config import Budgets
from rsched.runs.transcript import Transcript

from .loop import EngineLoop
from .run_context import RunContext

log = logging.getLogger("rsched.runtime")


def _ensure_decomposed(routine_dir: Path, cfg, server) -> None:
    """A routine created as (workflow + instruction) but not yet turned into files — the
    clarify session is exactly this — has no main.md. Decompose its workflow against its
    instruction now (the SAME operation scaffold does at creation), so the run follows tailored
    MARKDOWN, never a raw pattern. Degrades to the whole workflow rendered as main.md if no
    endpoint is available.
    """
    if (routine_dir / "main.md").exists() or not cfg.workflow_slug:
        return
    from rsched.authoring.adapt import decompose
    from rsched.library.pyworkflow import dump_markdown
    from rsched.library.repo import head_commit
    from rsched.library.workflows import read_workflow

    instruction = (routine_dir / "instruction.md").read_text(encoding="utf-8") \
        if (routine_dir / "instruction.md").exists() else ""
    result = decompose(server, cfg.workflow_slug, instruction)
    try:
        meta, _ = read_workflow(server.libraries_home, cfg.workflow_slug)
    except FileNotFoundError:
        meta = {}
    main_meta = {"name": cfg.name, "slug": cfg.slug,
                 "materialized_from": {"slug": cfg.workflow_slug,
                                       "commit": head_commit(server.libraries_home),
                                       "version": meta.get("version", 0)}}
    if meta.get("tools") is not None:
        main_meta["tools"] = meta["tools"]
    from rsched.core.paths import atomic_write

    (routine_dir / "stages").mkdir(exist_ok=True)
    for stage_name, stage_body in result["stages"].items():
        atomic_write(routine_dir / "stages" / f"{stage_name}.md", stage_body.rstrip() + "\n")
    atomic_write(routine_dir / "main.md", dump_markdown(main_meta, result["main"]))


# A run must carry enough cache traffic for the ratio to mean anything; the floor sits where
# the states are unambiguous (a working loop reads many tokens per token written, a broken
# one under 1).
CACHE_SHARE_FLOOR = 0.5
CACHE_SHARE_MIN_TOKENS = 200_000


def _log_cache_health(ctx: RunContext, slug: str) -> None:
    """Emit `cache_read_degraded` when a finished run re-wrote its prompt instead of
    re-reading it. Volume hides this: the run's token count FALLS while its bill rises, so
    nothing else in the record reads as wrong. Best-effort like every telemetry write here.
    """
    from rsched.endpoints import cache_read_share
    from rsched.health.log import log_health_event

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
    ones before them — same thresholds as the routine page's flag, keyed on TIME — and only
    after the fleet has said WHOSE regression it is.

    Time-keyed because the costliest regressions (a library RULE revision) move no recipe, so
    the version-keyed flag cannot see them; this pushes the reading into the stream the
    nightly audit reads. The same window is first read across the fleet
    (`readmodels/trend_attribution`, F568/F574): a host-wide condition carries no routine, an
    isolated regression is still named.

    Called after this run's own usage record is written, so the flag includes it.
    """
    from rsched.fleet.incarnations import live_runs, resolver
    from rsched.health.log import log_health_event
    from rsched.measures.regression import recent_trend
    from rsched.measures.trend_attribution import attribute, event_payload
    from rsched.runs.usage_stream import usage_records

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


def load_workflow(routine_dir, cfg) -> tuple[str, dict, list[str] | None]:
    """Load the routine's OWN main.md body (the recipe was materialized into it at generation).
    Returns (main_body, provenance, allowed_tools).

    A routine's RECIPE is self-contained: nothing is read from the workflow library at run time,
    and the model reads the stage modules under stages/ on demand via read_file (main.md routes
    to them). The general RULES it holds are the exception by design — they live once in the
    library and are read with `read_rule`, so a revision reaches every holder at once.
    """
    main = routine_dir / "main.md"
    if not main.exists():
        raise RuntimeError(f"routine {cfg.slug!r} has no main.md — cannot run")
    try:
        meta, mbody = frontmatter.parse(main.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:  # fail loud: silently losing meta would drop the tools allowlist
        raise RuntimeError(
            f"routine {cfg.slug!r}: main.md frontmatter is invalid YAML: {exc}") from exc
    body = mbody.strip()
    raw_src = meta.get("materialized_from")
    src = raw_src if isinstance(raw_src, dict) else {}
    prov = {"slug": src.get("slug", cfg.workflow_slug),
            "commit": src.get("commit", cfg.workflow_commit), "version": src.get("version", 0)}
    raw_tools = meta.get("tools")
    tools = raw_tools if isinstance(raw_tools, list) else None
    return body, prov, tools


def run_routine(routine_dir: Path, server: ServerConfig, *, run_ts: str | None = None,
                model_overrides: dict | None = None,
                effort_overrides: dict | None = None, on_event=None,
                resume_from: str | None = None) -> tuple[str, Path]:
    """Execute one run of the routine at routine_dir. Returns (final status, run dir).
    on_event(obj) is called for every transcript event (used by `rsched run-once`). When
    resume_from is a prior run's ts, that run dir is reused and its transcript is rehydrated
    into the prompt so the run continues where it left off (with a fresh budget window).
    """
    cfg, problems = load_routine(routine_dir)
    if cfg is None:
        raise RuntimeError("; ".join(problems))
    # every non-fatal load problem is best-effort by design (the registry surfaces them);
    # only an unloadable file (cfg None) stops a run
    if model_overrides:
        cfg.models.update(model_overrides)
    if effort_overrides:
        cfg.efforts.update(effort_overrides)
    registry = EndpointRegistry(server)
    ts = resume_from or run_ts or make_run_ts()
    run_dir = routine_dir / "runs" / ts
    if resume_from and not run_dir.is_dir():
        raise RuntimeError(f"cannot resume {ts}: run dir not found")
    run_dir.mkdir(parents=True, exist_ok=True)
    # append mode — resume adds after the tail; on_event echoes every event to the caller
    transcript = Transcript(run_dir / "transcript.jsonl", on_event=on_event)
    _, orch_ref = registry.for_model("main", cfg.models, cfg.efforts)
    ctx = RunContext(routine=cfg, server=server, registry=registry, run_ts=ts,
                     run_dir=run_dir, transcript=transcript,
                     budgets=Budgets.from_config(cfg.budgets))
    from rsched.runs import brief as brief_mod

    ctx.brief = brief_mod.read(run_dir)          # written by the runner for a hand-started run
    # Stamp the recipe version that produces this run (snapshots uncommitted recipe edits
    # first; None for unversioned dirs). Lands in status.json + the usage record.
    from rsched.library.recipe_versions import current_recipe_commit

    ctx.recipe_commit = current_recipe_commit(routine_dir, routines_home=server.routines_home)
    if not resume_from:
        _ensure_decomposed(routine_dir, cfg, server)   # workflow + instruction → main.md, if needed
    body, prov, allowed_tools = load_workflow(routine_dir, cfg)
    # instruction.md is only a transient compile seed; a missing one is normal.
    instruction = ((routine_dir / "instruction.md").read_text(encoding="utf-8")
                   if (routine_dir / "instruction.md").exists() else "")
    if not resume_from:            # a resumed run keeps the original header (append-only)
        transcript.header(run_id=ctx.run_id, routine=cfg.slug, workflow=prov,
                          orchestrator={"endpoint": orch_ref.endpoint, "model": orch_ref.model},
                          brief=ctx.brief)
    # Mount every bound machine's `share` (sshfs) at <routine>/mnt/<name>/ for the run's
    # lifetime. Best-effort; unmounted in the finally on EVERY exit path.
    from rsched.machines import mounts as share_mounts

    mounts, unavailable = share_mounts.mount_routine_shares(cfg, server)
    # A share that did not come up is named as unavailable, not left as an empty dir (R514).
    ctx.mounted_shares = {m.name for m in mounts}
    ctx.unavailable_shares = unavailable
    # who each bound machine's login is, asked of the box once
    # (rsched/machines/privilege.py)
    from rsched.machines.privilege import ensure_probed

    ensure_probed(server, list(cfg.machines or []))
    try:
        engine = EngineLoop(ctx, body, instruction,
                            allowed_tools=allowed_tools, resume=bool(resume_from))
        status = engine.run()
        from rsched.engine import overhead
        from rsched.engine.finish import outcome, recipeproposal, reviseleg, runrecord
        from rsched.library.repo import head_commit
        from rsched.measures import overhead_alarm
        from rsched.runs.usage_stream import REVISE_LEG, log_workflow_usage

        # A narrow revise leg did no task (engine/finish/reviseleg.py): the outcome reading and the
        # per-run telemetry are the proposing leg's, and stay as it left them.
        leg = reviseleg.active(engine)
        if not leg:
            # the routine's outcome measures and the run's process overhead, recorded beside
            # what the run cost
            ctx.outcome_measures = outcome.measure(ctx)
            ctx.overhead = overhead.of_run(ctx.run_dir, ctx.routine.dir)
            if ctx.outcome_measures is not None or ctx.overhead is not None:
                ctx.write_status()

        log_workflow_usage(server.routines_home, routine=cfg.slug, run_id=ctx.run_id,
                           workflow=prov.get("slug") or "", depth=0, status=status,
                           turns=ctx.turn, usage=ctx.usage, referrals=ctx.referrals,
                           recipe_commit=ctx.recipe_commit,
                           # a rule revision moves no recipe commit, so date it here
                           library_commit=head_commit(server.libraries_home),
                           utils=ctx.util_stats,
                           asks_deferred=ctx.asks_deferred,
                           compression=ctx.compression_stats,
                           # what made the run and how it went (engine/finish/runrecord.py)
                           fingerprint=runrecord.fingerprint(ctx, orch_ref),
                           quality=runrecord.quality(ctx), outcome=ctx.outcome_measures,
                           leg=REVISE_LEG if leg else "")
        if leg:
            return status, run_dir
        _log_cache_health(ctx, cfg.slug)
        # the routine's process-overhead invariant, read over the row that just landed — for a
        # run with a recipe of its own, the one thing the remedy revises (not a conversation)
        if recipeproposal.asks_for_revisions(ctx):
            overhead_alarm.file_if_high(server.routines_home, cfg.slug, ctx.run_id, routine_dir)
        # The cost-trend flag is a per-RUN judgement, so it belongs here; the fleet-wide
        # util-stats snapshot is the daemon's (`daemon/watches/util_stats_watch.py`).
        try:
            _log_cost_trend(ctx, cfg.slug)
        except Exception:  # stats telemetry must never break a run — but leave a breadcrumb
            log.warning("run-end telemetry failed (cost trend)", exc_info=True)
        return status, run_dir
    finally:
        share_mounts.unmount_routine_shares(mounts)
