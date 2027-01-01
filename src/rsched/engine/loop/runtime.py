"""Top-level run entry: load the routine, make sure its recipe is materialized into main.md,
wire the transcript, and drive one EngineLoop to completion.

The daemon (via `rsched engine-run`) and `rsched run-once` enter here. A routine is
self-contained at run time — its recipe was decomposed into its own main.md + stages/ at
creation (or here, on first run, for a routine created as workflow + instruction only), and
nothing of it is read from the workflow library. What a finished run leaves on the books is
`runend.py`.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import frontmatter
import yaml

from rsched.authoring.decompose import decompose
from rsched.authoring.recipe import write_recipe
from rsched.config import RoutineConfig, ServerConfig, load_routine
from rsched.core import scratch
from rsched.core.ids import run_ts as make_run_ts
from rsched.endpoints import EndpointRegistry
from rsched.engine.budgets.ledger import Budgets
from rsched.engine.finish import reviseleg
from rsched.library.recipe_versions import current_recipe_commit
from rsched.machines import mounts as share_mounts
from rsched.machines.privilege import ensure_probed
from rsched.runs import brief as brief_mod
from rsched.runs import isolation, runkind
from rsched.runs.transcript import Transcript

from . import control, machinelease, runend
from .loop import EngineLoop
from .run_context import RunContext


def _instruction(routine_dir: Path) -> str:
    """The routine's instruction.md — only a transient compile seed, so a missing one is
    normal.
    """
    path = routine_dir / "instruction.md"
    return path.read_text(encoding="utf-8") if path.exists() else ""


def _ensure_decomposed(routine_dir: Path, cfg: RoutineConfig, server: ServerConfig) -> None:
    """A routine created as (workflow + instruction) but not yet turned into files — the
    clarify session is exactly this — has no main.md. Decompose its workflow against its
    instruction now (the SAME operation scaffold does at creation), so the run follows tailored
    MARKDOWN, never a raw pattern. Degrades to the whole workflow rendered as main.md if no
    endpoint is available.
    """
    if (routine_dir / "main.md").exists() or not cfg.workflow_slug:
        return
    write_recipe(routine_dir, decompose(server, cfg.workflow_slug, _instruction(routine_dir)),
                 name=cfg.name, slug=cfg.slug)


def load_workflow(routine_dir: Path, cfg: RoutineConfig) -> tuple[str, dict, list[str] | None]:
    """The routine's OWN main.md, as `(body, provenance, allowed_tools)`.

    A routine's RECIPE is self-contained: the model reads the stage modules under stages/ on
    demand via read_file (main.md routes to them). The general RULES it holds are the exception
    by design — they live once in the library and are read with `read_rule`, so a revision
    reaches every holder at once.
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
                effort_overrides: dict | None = None,
                on_event: Callable[[dict], None] | None = None,
                resume_from: str | None = None) -> tuple[str, Path]:
    """Execute one run of the routine at `routine_dir`: `(final status, run dir)`.

    `on_event(obj)` is called for every transcript event (`rsched run-once` echoes them). When
    `resume_from` is a prior run's ts, that run dir is reused and its transcript is rehydrated
    into the prompt, so the run continues where it left off with a fresh budget window.
    """
    cfg, problems = load_routine(routine_dir)
    if cfg is None:
        raise RuntimeError("; ".join(problems))
    # asked here too: `run-once` has no runner before it, and the file may have changed since the
    # runner read it
    if why := isolation.refusal(server, cfg):
        raise RuntimeError(why)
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
    ctx.brief = brief_mod.read(run_dir)          # written by the runner for a hand-started run
    # Stamp the recipe version that produces this run (snapshots uncommitted recipe edits
    # first; None for unversioned dirs). Lands in status.json + the usage record.
    ctx.recipe_commit = current_recipe_commit(routine_dir, routines_home=server.routines_home)
    if not resume_from:
        _ensure_decomposed(routine_dir, cfg, server)   # workflow + instruction → main.md, if needed
    body, prov, allowed_tools = load_workflow(routine_dir, cfg)
    instruction = _instruction(routine_dir)
    if not resume_from:            # a resumed run keeps the original header (append-only)
        transcript.header(run_id=ctx.run_id, routine=cfg.slug, workflow=prov,
                          orchestrator={"endpoint": orch_ref.endpoint, "model": orch_ref.model},
                          brief=ctx.brief)
    # Mount every bound machine's `share` (sshfs) at <routine>/mnt/<name>/ for the run's
    # lifetime. Best-effort; unmounted in the finally on EVERY exit path. A share that did not
    # come up is named as unavailable, not left as an empty dir.
    mounts, unavailable = share_mounts.mount_routine_shares(cfg, server)
    ctx.mounted_shares = {m.name for m in mounts}
    ctx.unavailable_shares = unavailable
    ensure_probed(server, list(cfg.machines or []))   # who each bound machine's login is
    try:
        # The scratch folder is in force before the first command is composed and until the last
        # one has ended: the jail opens it in place of the host's /tmp.
        with scratch.entered(routine_dir, ts), \
                machinelease.held(ctx, lambda: control.abort_requested() or ctx.aborted()):
            engine = EngineLoop(ctx, body, instruction,
                                allowed_tools=allowed_tools, resume=bool(resume_from))
            status = engine.run()
            runend.record(ctx, status, workflow_slug=prov.get("slug") or "", orch_ref=orch_ref,
                          revise_leg=bool(reviseleg.active(engine)))
        # Only a run that is over for good gives its scratch back here. Any other ending may be
        # resumed, and a conversation's finish is one reply of many: the daemon removes what
        # nobody came back for (`daemon/watches/scratch.py`).
        if status in ("ok", "partial") and not runkind.is_conversation(ctx):
            scratch.remove(routine_dir, ts)
        return status, run_dir
    finally:
        share_mounts.unmount_routine_shares(mounts)
