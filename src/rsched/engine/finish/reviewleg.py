"""The REVIEW LEG — a routine run that had something to learn from looks back once, at its end.

Memory curation moves to a short leg after the task, run by the close-out BEFORE the finish
event and the autocommit, so its notes are committed with the run. It runs only when the run's
OWN RECORD gave a reason (`triggers`), never on a counter. Same message list, model and schema,
so the prefix is served from cache: the narrow allowlist (`LEG_KINDS`) is enforced at
VALIDATION, never by changing what is sent. Every event carries `review_leg`, so the task's
measures leave it out, and a leg that fails costs the run nothing but the leg.
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from rsched.endpoints.base import EndpointError
from rsched.engine.actions import actionroute, sidefields
from rsched.engine.actions.replyactions import unexecuted_row
from rsched.engine.files import mediaops
from rsched.engine.loop import enginenote
from rsched.engine.loop.control import POLL_S, RunAborted
from rsched.engine.loop.run_context import work_dir
from rsched.engine.memory import notereads
from rsched.engine.models.completion import next_action
from rsched.engine.observations.outcome import is_failure
from rsched.engine.observations.render import live_observation, with_tails
from rsched.engine.reminders import ops as reminder_ops

from . import recipeproposal, reviseleg

log = logging.getLogger(__name__)

#: What the leg may emit, before the routine's own `tools:` narrowing.
LEG_KINDS = frozenset({"memory_read", "memory_write", "read_file", "finish"})

#: The leg's backstops — never a pace.
REVIEW_TURNS = 6
REVIEW_MAX_S = 300

#: A run shorter than this had too little to look back on.
MIN_TURNS = 6

#: Failed actions, refused replies and long-unread notes that make a reason by themselves.
FAILED_MIN = 2
REJECTED_MIN = 2
UNREAD_MIN = 3

#: Why a reply's later actions did not run in this leg.
CHAIN_REASON = "the review leg runs one action per reply"


def _kinds(loop: Any) -> set[str]:
    """What the leg may emit: `LEG_KINDS` within the routine's own `tools:` narrowing."""
    allowed = getattr(loop, "allowed_tools", None)
    return set(LEG_KINDS) if allowed is None else (set(LEG_KINDS) & set(allowed)) | {"finish"}


def _excluded(loop: Any, status: str, *, authored: bool, aborted: bool) -> bool:
    """Runs that get no review leg whatever their record says: aborted or engine-failed, a
    child, conversation, detached task, revise or admin leg, a short run, one that spent a
    budget, and one that already kept its own notes.
    """
    ctx = loop.ctx
    return bool(
        aborted or status == "aborted" or (status == "failed" and not authored)
        or not getattr(ctx.server, "review_leg", False)
        or bool(os.environ.get("RSCHED_SKIP_REVIEW_LEG"))   # the test suite's knob (conftest)
        or not recipeproposal.asks_for_revisions(ctx)   # depth 0, a routine, not detached
        or reviseleg.active(loop) or getattr(loop, "admin_leg", False)
        or ctx.turn < MIN_TURNS or getattr(loop, "_finish_reserved", False)
        or ctx.budget_spent()
        or "memory_write" in getattr(loop, "executed_kinds", set())
        or not (_kinds(loop) - {"finish"}))


def triggers(loop: Any, status: str, *, authored: bool, aborted: bool) -> list[str]:
    """Why this run gets a review leg, in words for its note — [] when it does not."""
    if _excluded(loop, status, authored=authored, aborted=aborted):
        return []
    ctx = loop.ctx
    reasons: list[str] = []
    if (failed := sum((getattr(loop, "failures", None) or {}).values())) >= FAILED_MIN:
        reasons.append(f"{failed} of its actions failed")
    if ctx.holds:
        reasons.append(f"{ctx.holds} action(s) were held by a caution")
    if ctx.schema_retries >= REJECTED_MIN:
        reasons.append(f"{ctx.schema_retries} of its replies were refused")
    shape = getattr(loop, "shape", None)
    if getattr(loop, "_sheds", 0) or (shape is not None and shape.warnings):
        reasons.append("the engine warned it was going round in circles")
    if ctx.interventions or ctx.user_replies:
        reasons.append("a person wrote to it while it worked")
    if status in ("partial", "failed"):
        reasons.append(f"it finished {status}")
    if len(notereads.unread(Path(ctx.routine.dir) / ".memory")) >= UNREAD_MIN:
        reasons.append(f"some notes have gone unread for {notereads.UNREAD_RUNS} runs")
    return reasons


def maybe_run(loop: Any, status: str, summary: str, *, authored: bool, aborted: bool) -> str:
    """Run the leg when the run earned one; return what the run's summary gains — the leg's
    line, and its RECIPE REVISION lines for the one proposal card. Called by the close-out.
    """
    reasons = triggers(loop, status, authored=authored, aborted=aborted)
    if not reasons:
        return ""
    ctx = loop.ctx
    rec: dict = {"reasons": reasons, "turns": 0, "wrote": [], "deleted": [], "summary": ""}
    saved = (loop.allowed_tools, loop.assists.declared)
    try:
        _drive(loop, status, rec)
    except (RunAborted, EndpointError) as exc:
        rec["stopped"] = type(exc).__name__
    except Exception as exc:   # the leg is extra: it must never cost the run its close-out
        log.warning("review leg failed for %s", ctx.run_id, exc_info=True)
        rec["stopped"] = f"{type(exc).__name__}: {exc}"[:200]
    finally:
        loop.allowed_tools, loop.assists.declared = saved
        loop.review_leg = False
    ctx.review = {k: v for k, v in rec.items() if k != "summary"}
    revisions = [line for line in recipeproposal.extract(rec["summary"])
                 if line not in summary]
    return result_line(rec) + "".join(
        f"\n{recipeproposal.MARKER} {line}" for line in revisions)


def _drive(loop: Any, status: str, rec: dict) -> None:
    """The leg's own turns: one action per reply, under the narrowed allowlist, until its
    finish or a backstop. Fills `rec` as it goes.
    """
    ctx = loop.ctx
    loop.allowed_tools = _kinds(loop)
    loop.assists.declared = []
    loop.review_leg = True
    mem_dir = work_dir(ctx) / ".memory"
    enginenote.append(loop, opening_note(
        status, rec["reasons"], kinds=sorted(loop.allowed_tools), turns=REVIEW_TURNS,
        unread=notereads.unread(Path(ctx.routine.dir) / ".memory"),
        revisions=recipeproposal.asks_for_revisions(ctx),
        reminders=bool(ctx.grants and ctx.grants.reminders_on)), review_leg=True)
    read: set[str] = set()
    started = time.monotonic()
    while (rec["turns"] < REVIEW_TURNS and time.monotonic() - started < REVIEW_MAX_S
           and not loop._aborted() and not ctx.budget_spent()):
        action, usage = next_action(loop)
        ctx.add_usage(usage)
        if action is None:
            rec["stopped"] = "no valid action"
            return
        queued = [a for a in loop.chain_queue if isinstance(a, dict)]
        loop.chain_queue, loop.unexecuted = [], []
        action = {k: v for k, v in action.items() if k != "background"}
        ctx.turn += 1
        rec["turns"] += 1
        ctx.transcript.event("assistant_action", dict(action), turn=ctx.turn, usage=usage,
                             review_leg=True)
        sidefields.land(loop, action)
        loop.messages.append({"role": "assistant",
                              "content": json.dumps(action, ensure_ascii=False)})
        if action["kind"] == "finish":
            rec["summary"] = str(action.get("summary") or "").strip()
            return
        obs = _gate(action, mem_dir, read, rec) or actionroute.dispatch_action(loop, action, ctx)
        if queued:
            obs = {**obs, "not_executed": [unexecuted_row(a) for a in queued],
                   "chain_stopped": CHAIN_REASON}
        _account(action, obs, read, rec)
        tails = reminder_ops.apply_ops(loop, action, poll_s=POLL_S)
        ctx.transcript.event("observation", with_tails(mediaops.without_bytes(obs), tails),
                             turn=ctx.turn, review_leg=True)
        loop.messages.append({"role": "user", "content": live_observation(obs, ctx) + tails})
    rec["stopped"] = "backstop"


def _gate(action: dict, mem_dir: Path, read: set[str], rec: dict) -> dict | None:
    """The leg's two note guards — an error observation, or None to dispatch: an existing note
    is revised only after this leg READ it, and deleted only once read AND folded into a note
    written this leg.
    """
    if action.get("kind") != "memory_write":
        return None
    name = str(action.get("name") or "")
    if action.get("delete"):
        if name in read and any(w != name for w in rec["wrote"]):
            return None
        return {"kind": "memory_write", "name": name, "error":
                "the review leg deletes a note only to FOLD it into another: memory_read it, "
                "write the note that now carries what it held, then delete it"}
    if (mem_dir / f"{name}.md").is_file() and name not in read:
        return {"kind": "memory_write", "name": name, "error":
                f"note {name!r} exists — memory_read it in this leg before you revise it"}
    return None


def _account(action: dict, obs: dict, read: set[str], rec: dict) -> None:
    """Book a landed action: which notes this leg has read, written and deleted."""
    if is_failure(obs):
        return
    name = str(action.get("name") or "")
    if action.get("kind") == "memory_read" and name and obs.get("content") is not None:
        read.add(name)
    elif action.get("kind") == "memory_write":
        (rec["deleted"] if obs.get("deleted") else rec["wrote"]).append(name)


def opening_note(status: str, reasons: list[str], *, kinds: list[str], turns: int,
                 unread: list[str], revisions: bool, reminders: bool) -> str:
    """The ENGINE NOTE that opens the leg (prompt surface, docs/prompt-anatomy.md).

    "Nothing to keep" is stated as a complete answer on purpose: a leg pressed to always write
    something produces the bookkeeping the overhead measurement exists to catch.
    """
    why = "; ".join(reasons)
    text = (
        f"REVIEW LEG. This run has FINISHED (status {status}); its result stands and nothing "
        f"you do now changes it. Before it closes, look back over this run once — because {why} "
        "— for what a LATER run of this routine should know and would otherwise learn the hard "
        "way again: a trap that cost turns, a route that finally worked, a constraint nobody "
        f"wrote down. You hold only {', '.join(kinds)}, for at most {turns} turns, and none of "
        "it counts against the task. Keep it in your notes, and keep it well:\n"
        "- only what this run SHOWED — a result or an error you can point to; never a guess, "
        "and never one request turned into a standing rule;\n"
        "- as a general rule with one clause of why — no dates, run ids or ticket numbers; the "
        "same lesson twice is ONE rule;\n"
        "- in the note that already covers it — memory_read it first (a note you have not read "
        "in this leg cannot be overwritten) and correct it in place, never by appending an "
        "'update:' line;\n"
        "- with `stale_after` set when it states what will go out of date — a price, a deadline, "
        "a version, someone's availability — so a later run checks it instead of trusting it;\n"
        "- never that a tool or source CANNOT do something because it failed once here — that "
        "hardens into a refusal later runs cite against themselves — and never an unresolved "
        "failure written up as a working method.")
    if unread:
        text += ("\nNo run has read these notes in many runs: " + ", ".join(unread[:12])
                 + ". Where one is covered by another note, fold it in: read both, write the "
                 "note that keeps what it held, then delete it. Otherwise leave it.")
    if reminders:
        text += ("\nA caution about one specific action of yours belongs in `remind`, not in "
                 "a note.")
    if revisions:
        text += ("\nIf your RECIPE cost this run turns and your summary did not already say so, "
                 "end this leg's finish summary with one `RECIPE REVISION: <file> — <change>` "
                 "line per revision, each a general rule with its reason.")
    return text + ("\nNothing worth keeping is a complete answer: then finish at once, status ok, "
                   "summary 'nothing to keep'.")


def result_line(rec: dict) -> str:
    """What the run's summary gains — the engine's record of the leg, one line."""
    parts = [f"{rec['turns']} turn{'s' if rec['turns'] != 1 else ''}"]
    if rec.get("wrote"):
        parts.append("notes written: " + ", ".join(dict.fromkeys(rec["wrote"])))
    if rec.get("deleted"):
        parts.append("folded and deleted: " + ", ".join(dict.fromkeys(rec["deleted"])))
    if not rec.get("wrote") and not rec.get("deleted"):
        parts.append("nothing kept")
    if stopped := rec.get("stopped"):
        parts.append(f"stopped: {stopped}")
    return f"\n[Review leg ({'; '.join(rec['reasons'])}): {'; '.join(parts)}.]"
