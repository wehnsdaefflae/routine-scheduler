"""status.json — the root run's live state, serialized in one atomic write.

The engine process is its only writer; the daemon and the web UI read it. Keys are present only
when they have something to say, so a live run carries no answer it does not have yet.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

from rsched.core import pidident
from rsched.core.ids import now_iso
from rsched.core.paths import atomic_write_json
from rsched.engine.budgets import turnwindow
from rsched.engine.finish import deliverables

if TYPE_CHECKING:
    from .run_context import RunContext


def _vm_hwm_kb() -> int | None:
    """This engine process's peak resident memory in kB, or None where `/proc` cannot say.

    Sampled by every status write, so the last one before the kernel kills a run says how close
    to the host's memory it got.
    """
    try:
        for line in Path("/proc/self/status").read_text(encoding="ascii").splitlines():
            if line.startswith("VmHWM:"):
                return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        return None
    return None


def write(ctx: RunContext) -> None:
    """Write `ctx`'s current state to its run dir's status.json."""
    budgets = turnwindow.budget_block(ctx)
    if ctx.finished_window is not None:
        budgets["finished_window"] = ctx.finished_window
    atomic_write_json(ctx.run_dir / "status.json", {
        "run_id": ctx.run_id,
        "pid": os.getpid(),
        # WHICH process that pid is. A recorded pid outlives its process and the kernel reuses
        # ids, so the number alone cannot tell a live engine from a stranger given its id since
        # — and the abort path SIGKILLs the pid's whole process group. The start time does not
        # repeat when an id does (core/pidident.py). Absent when this host cannot read one,
        # which leaves every reader's liveness-only behaviour unchanged.
        **({"pid_started": started} if (started := pidident.own_start()) is not None else {}),
        "state": ctx.state,
        "outcome": ctx.outcome,
        "started": ctx.run_ts,
        "updated": now_iso(),
        "turn": ctx.turn,
        # active wall clock across ALL legs; the final write freezes the run's duration
        "elapsed_s": int(ctx.elapsed_total_s()),
        "phase": ctx.phase,
        # the PATH through the recipe: declared stages entered and never entered
        "stages": ctx.stage_coverage(),
        "question": ctx.question,
        "usage": ctx.usage_total(),
        "model": ctx.main_model,
        "deliberation": ctx.deliberation,
        "schema_retries": ctx.schema_retries,
        "schema_forcefails": ctx.schema_forcefails,
        "referrals": ctx.referrals,
        "refusal_level": ctx.refusal_level, "takeover_left": ctx.takeover_left,
        # the recipe version that produced this run (null: unversioned dir)
        "recipe_commit": ctx.recipe_commit,
        "utils": ctx.util_stats, "prompt_segments": ctx.prompt_segments,
        "asks_deferred": ctx.asks_deferred,
        "claims_challenged": ctx.claims_challenged,
        "claims_disputed": ctx.claims_disputed,
        "holds": ctx.holds,
        "interventions": ctx.interventions,
        "reports_open": ctx.reports_open,
        # the finish's own accounting (engine/finish/accounting.py)
        "accounting": ctx.accounting,
        **({"attention": ctx.attention} if ctx.attention else {}),   # the run's attention marks
        **({"brief": ctx.brief} if ctx.brief else {}),
        **({"goals": ctx.goals} if ctx.goals else {}),
        **({"final": ctx.final} if ctx.final is not None else {}),
        **({"outcome_measures": ctx.outcome_measures} if ctx.outcome_measures else {}),
        **({"overhead": ctx.overhead} if ctx.overhead else {}),
        # WHAT THE RUN PRODUCED, collected at the close-out by the engine and never declared by
        # the model (engine/finish/deliverables.py). A live run has no answer yet, so no key at all.
        **({"deliverables": produced} if (produced := deliverables.recorded(ctx)) else {}),
        # the job being worked on right now (engine/jobs/jobops.py): the live tail's "where is it"
        **({"job": ctx.job_id} if ctx.job_id else {}),
        # peak resident memory of the engine process (kB), read at close-out for an OOM
        "vm_hwm_kb": _vm_hwm_kb(),
        # THIS WINDOW's remainders (`turn` above is cumulative). The same reading renders
        # the per-turn BUDGET LEFT tail, so prompt and file cannot disagree.
        "budgets": budgets,
    })
