"""BUILDING a child run: its directory and files on disk, its context, its engine loop.

One builder for every in-engine mode (`child.py`): they differ only in how the parent schedules
them and how the budget is sliced. While it runs a child is a real routine under
`runs/<ts>/sub/<n>/`, so its reads resolve under its own dir and it can itself decompose.
Starting, watching and collecting it is `manager.py`'s.
"""

from __future__ import annotations

import copy
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from rsched.authoring import recipe
from rsched.config.base import supervisor_role
from rsched.core.paths import atomic_write
from rsched.engine.loop.run_context import RunContext
from rsched.health.log import log_health_event
from rsched.permissions import entities
from rsched.runs import abortmark
from rsched.runs.transcript import Transcript

from . import child

if TYPE_CHECKING:
    from rsched.config.routine import RoutineConfig
    from rsched.engine.loop.loop import EngineLoop

#: The pattern a child runs when its action names none.
DEFAULT_WORKFLOW = "general-task"
#: The `model` overrides that are ROLES resolved through the routine's own model map; any other
#: value but `uncensored` (which may be unconfigured) is a catalog name.
MODEL_ROLES = ("main", "tool_call", "supervisor")

#: The recipe a child runs when the library, or the pattern it asked for, is unavailable.
FALLBACK_SUB_BODY = """## Run flow
1. Read your instruction carefully; orient with the cheapest possible looks.
2. Do the work it describes, step by step. Prefer `gu` utils; verify what you produce.
3. If something the instruction assumes is missing or broken, say so in your summary.
## Phases
- **only** — single phase.
## Completion criteria
- Finish as soon as the instruction is fulfilled (status ok) or precisely blocked
  (partial/failed). Your finish summary is the ONLY thing the parent sees — pack the
  result, key facts, and file paths into it."""


def inheritable_resources(granted_now: set[str], granted_once: set[str]) -> set[str]:
    """The parent grants a child run inherits: RESOURCE entities only, and never a once-armed
    one — "one action" must not become a child's whole-run grant.

    Reach is not authority: a child REACHES what the routine reaches (its `scripts/`, roots,
    plain utils) but holds no reserved capability.
    """
    return {e for e in granted_now
            if entities.is_resource(e) and e not in granted_once}


@dataclass
class ChildRun:
    """One in-engine child run: its context and loop, and what its parent still owes it — an
    exit announced once, a hand-back and usage collected once. `mode` says only how the parent
    SCHEDULES it.
    """

    n: int
    label: str
    workflow: str
    ctx: RunContext
    loop: EngineLoop
    abort_event: abortmark.AbortEvent    # set with the REASON the parent stopped it
    started_mono: float
    mode: str = child.PARALLEL         # a child.MODE_NOUN key — the scheduling mode only
    parent_dir: Path | None = None     # where the hand-back lands (handback.dirname)
    collected_paths: tuple[str, ...] = ()   # what actually landed there, parent-relative
    note: str = ""                     # e.g. "recipe X unavailable — builtin fallback"
    status: str = "running"            # running | ok | partial | failed | aborted
    summary: str = ""
    ended_mono: float | None = None    # when its thread finished — freezes `elapsed_s`
    announced: bool = False            # parent notified of exit?
    announced_start: bool = False      # the `spawn` hook point fired for it?
    collected: bool = False            # usage folded into the parent?
    done: threading.Event = field(default_factory=threading.Event)


def _highest_child_number(run_dir: Path) -> int:
    """The highest child number any leg of this run has used, at any depth; 0 when none.

    The child directories ARE the record — `sub/<n>/` for the run's own children,
    `sub/<n>/sub/<m>/` for theirs — and they outlive the leg that made them. Only numbered
    directories are walked, so the cost is the size of the child tree, not of its files.
    """
    top, pending = 0, [run_dir / "sub"]
    while pending:
        here = pending.pop()
        try:
            numbered = [p for p in here.iterdir() if p.name.isdecimal()]
        except OSError:          # no `sub/` here (yet) — nothing numbered below it
            continue
        for p in numbered:
            top = max(top, int(p.name))
            pending.append(p / "sub")
    return top


def claim_child(parent_ctx: RunContext) -> int:
    """Count one more child against the tree's allowance and claim its NUMBER and directory.
    The caller holds `parent_ctx.sub_lock` and has checked the allowance under it.

    `sub_counter` counts the children admitted this LEG; the number is one past the highest any
    child of this RUN has used. Never the counter itself: it restarts at zero on a resumed leg
    while earlier legs' directories remain, and a reused number would share a transcript.
    """
    parent_ctx.sub_counter[0] += 1
    n = _highest_child_number(parent_ctx.root_run_dir) + 1
    while True:
        try:
            (parent_ctx.run_dir / "sub" / str(n)).mkdir(parents=True)
        except FileExistsError:  # unreachable after the scan — but never share a directory
            n += 1
            continue
        return n


def materialize_to_disk(server, slug: str, sub_dir: Path, prompt: str, *,
                        parent_slug: str = "", parent_run_id: str = "") -> tuple[str, str]:
    """Write the child's recipe and instruction into `sub_dir`; returns (effective slug, note).

    A pattern that cannot be read DEGRADES to the builtin body instead of failing, and files a
    health event: the child runs and nothing fails, so a broken library pattern would otherwise
    degrade every spawn on the instance in silence. `parent_slug`/`parent_run_id` name who
    asked, in that event; a caller outside a run (the detached task builder) has neither.
    """
    effective, note = slug, ""
    try:
        # a child is not decomposed (no per-spawn LLM call) — the whole workflow is its main.md
        main_md = recipe.materialize(server.libraries_home, slug)
    except Exception as exc:
        main_md = ("---\nname: Fallback\nslug: fallback\n"
                   "materialized_from: {slug: fallback, commit: '', version: 0}\n---\n\n"
                   + FALLBACK_SUB_BODY + "\n")
        effective = "(builtin-fallback)"
        note = f"recipe {slug!r} unavailable ({exc}) — builtin fallback"
        log_health_event(server.routines_home, "child_recipe_unavailable",
                         routine=parent_slug, run_id=parent_run_id,
                         detail=f"{slug}: {exc}", recipe=slug)
    atomic_write(sub_dir / "main.md", main_md)
    atomic_write(sub_dir / "instruction.md", prompt)
    return effective, note


def _model_ref(parent_ctx: RunContext, selector: str):
    """The catalog model a child runs on: a ROLE of the parent's routine, or a catalog name.
    The caller has already refused a selector nothing can serve (`manager._model_reason`).
    """
    models, efforts = parent_ctx.routine.models, parent_ctx.routine.efforts
    registry = parent_ctx.registry
    if selector == "uncensored":
        target = registry.for_uncensored(models, efforts)
        _, ref = target if target is not None else registry.for_model("main", models, efforts)
    elif selector in MODEL_ROLES:
        # `supervisor` resolves through MAIN while none is configured
        role = supervisor_role(models) if selector == "supervisor" else selector
        _, ref = registry.for_model(role, models, efforts)
    else:
        _, ref = registry.for_name(selector)
    return ref


def build_child(parent_ctx: RunContext, action: dict, *, n: int, label: str, mode: str,
                alloc_overrides: dict | None = None,
                emit: Callable[[str, dict], object]) -> ChildRun:
    """Materialize and wire ONE child, not started, into the directory `claim_child` made for
    number `n`. `alloc_overrides` pins part of its budget (an explicit `turns`); otherwise it
    gets half the parent's remainder. `emit` records `child_start` on the PARENT's transcript.
    """
    # deferred: loop imports this package at module level
    from rsched.engine.loop.loop import EngineLoop
    from rsched.engine.loop.runtime import load_workflow

    sub_dir = parent_ctx.run_dir / "sub" / str(n)
    recipe_slug, note = materialize_to_disk(parent_ctx.server,
                                            action.get("workflow") or DEFAULT_WORKFLOW, sub_dir,
                                            action["prompt"],
                                            parent_slug=parent_ctx.routine.slug,
                                            parent_run_id=str(parent_ctx.run_id))
    transcript = Transcript(sub_dir / "transcript.jsonl")
    # default MAIN: a child continues the routine's own work
    sub_ref = _model_ref(parent_ctx, str(action.get("model") or "main"))
    child_budgets = parent_ctx.child_budgets(overrides=alloc_overrides)
    child_ctx = RunContext(
        routine=_sub_routine(parent_ctx.routine, sub_dir, sub_ref,
                             deliberation=parent_ctx.deliberation),
        server=parent_ctx.server, registry=parent_ctx.registry, run_ts=parent_ctx.run_ts,
        run_dir=sub_dir, transcript=transcript, budgets=child_budgets,
        depth=parent_ctx.depth + 1, sub_n=n, sub_label=label,
        sub_counter=parent_ctx.sub_counter, sub_lock=parent_ctx.sub_lock,
        # Children inherit their parent's RESOURCES (see inheritable_resources); a shared
        # store is an ordinary fs write root, so it flows down too.
        granted_now=inheritable_resources(parent_ctx.granted_now,
                                          parent_ctx.granted_once),
        grant_args={e: v for e, v in parent_ctx.grant_args.items()
                    if entities.is_resource(e)},
        # Share mounts are provisioned once for the whole run tree; a child inherits which
        # ones are live along with the roots that reach them.
        mounted_shares=set(parent_ctx.mounted_shares),
        unavailable_shares=dict(parent_ctx.unavailable_shares),
        place=parent_ctx.place,
    )
    transcript.header(run_id=f"{parent_ctx.run_id}#sub{n}", routine=parent_ctx.routine.slug,
                      workflow={"slug": recipe_slug, "commit": "", "version": 0},
                      orchestrator={"endpoint": sub_ref.endpoint, "model": sub_ref.model},
                      depth=parent_ctx.depth + 1, parent=parent_ctx.run_id)
    body, _prov, tools = load_workflow(sub_dir, child_ctx.routine)
    abort_event = abortmark.AbortEvent()
    # The workflow's `tools:` allowlist binds the child exactly as it binds a top-level run.
    child_loop = EngineLoop(child_ctx, body, action["prompt"], abort_event=abort_event,
                            allowed_tools=tools)
    sub = ChildRun(n=n, label=label, workflow=recipe_slug, mode=mode, note=note,
                 ctx=child_ctx, loop=child_loop, abort_event=abort_event,
                 started_mono=time.monotonic(), parent_dir=parent_ctx.routine.dir)
    # `mode` and the allocated budget are payload EXTENSIONS of child_start, never a new
    # event type, so every existing consumer keeps working.
    emit("child_start", {"n": n, "label": label, "workflow": recipe_slug, "mode": mode,
                          "depth": parent_ctx.depth + 1,
                          "budget": {"turns": child_budgets.max_turns,
                                     "tokens": child_budgets.max_total_tokens},
                          "transcript": f"sub/{n}/transcript.jsonl"})
    return sub


def _sub_routine(routine: RoutineConfig, sub_dir: Path, ref, *,
                 deliberation: str = "") -> RoutineConfig:
    """A child's config: its OWN dir, the parent's fs roots inherited, the RESOLVED child
    model as its main (other roles inherited), permissions and capabilities off (a child
    holds nothing gated), and the parent's LIVE deliberation level.
    """
    r = copy.copy(routine)
    r.dir = sub_dir
    # Moving r.dir to sub/ must not drop the parent dir from the allowed roots.
    # Extend — never replace — so configured extra roots still apply.
    r.fs_read_roots = [*routine.fs_read_roots, routine.dir]
    r.fs_write_roots = [*routine.fs_write_roots, routine.dir]
    r.models = dict(routine.models)   # role → catalog NAME (tool_call/uncensored inherited)
    r.models["main"] = ref.name       # the resolved child model's catalog name → its main
    r.permissions = []
    r.capabilities = {}
    if deliberation:
        r.deliberation = deliberation
    return r
