"""The close-out every ending shares — authored finish, spent reserved turn, abort, transport
failure, fail-fast verdict.

The turn loop decides THAT a run ends; `finish_run` says what the ending records, in one fixed
order, so result.md, the ledger, the autocommit, the health event and the final status cannot
disagree: settle what is still in flight, let the ending add its lines to the summary, write
the finish event, then (depth 0) the result, the records and the commit.
"""

from __future__ import annotations

from typing import Any

from rsched.core.paths import atomic_write
from rsched.engine.asks import closingasks
from rsched.engine.assists import assist
from rsched.engine.background import background
from rsched.engine.budgets import turnwindow
from rsched.engine.goals import obligations
from rsched.engine.jobs import jobops
from rsched.engine.loop import archival
from rsched.engine.loop.run_context import RunContext
from rsched.engine.memory import notereads
from rsched.health import correction
from rsched.health.log import log_health_event
from rsched.messages import channels, inbox
from rsched.runs import abortmark, artifact_snapshots, revise, runkind

from . import deliverables, ledgerentry, recipeproposal, reviewleg, reviseleg
from .autocommit import autocommit

#: The lifecycle STATE each run status closes as. `partial` folds into `finished`; the status
#: itself stays visible as the run's `outcome`.
STATE_OF_STATUS = {"ok": "finished", "partial": "finished", "failed": "failed",
                   "aborted": "aborted"}


def aborted(loop: Any) -> str:
    """Close a run out as `aborted`, NAMING the actor that stopped it.

    A signal carries no sender, so the actor is resolved from what the door recorded BEFORE
    signalling (`rsched/runs/abortmark.py`) and rides the finish event as a field as well as the
    prose. An abort nothing recorded stays `unknown`.
    """
    mark = abortmark.resolve(loop.ctx.root_run_dir, loop.abort_event)
    return finish_run(loop, "aborted", mark.sentence, abort=mark)


def abort_fields(abort: abortmark.Abort) -> dict[str, object]:
    """What an abort files as FIELDS, built once for both surfaces that carry them.

    `actor` (who) and `cause` (the health stream's word for them) make aborts filterable.
    `unseen_s` is how long the abort went unseen between the door's stamp and the engine
    resolving it; it is DROPPED when nothing measured it, since a 0 would claim the engine was
    instant.
    """
    fields: dict[str, object] = {"actor": abort.actor, "cause": abort.cause}
    if abort.unseen_s is not None:
        fields["unseen_s"] = abort.unseen_s
    return fields


def normalize_escaped_newlines(text: str) -> str:
    r"""Repair a summary that DOUBLE-ESCAPED its newlines.

    A finish or report field is authored as JSON, where a real line break is written ``\\n``.
    A model that instead emits ``\\\\n`` yields a Python string carrying the literal two
    characters backslash-n, which render verbatim as ``\\n`` in the Markdown console, the
    dashboard last-outcome and the next run's digest.

    The tell of a WHOLESALE double-escape is unambiguous: the text carries literal ``\\n``
    (or ``\\t``) escapes and NOT ONE real newline. Then the author plainly meant line breaks,
    so the literal escapes are normalized to the real characters. If any real newline is
    already present, every literal ``\\n`` is left untouched — it is intentional (e.g. a code
    snippet or a quoted path), never a wholesale double-escape.
    """
    if not text or "\n" in text:
        return text
    if "\\n" not in text and "\\t" not in text:
        return text
    return text.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\\t", "\t")


def finish_run(loop: Any, status: str, summary: str, *, authored: bool = False,
               reply_to: str | None = None, final: bool | None = None,
               abort: abortmark.Abort | None = None) -> str:
    """Close the run out — every ending, authored or not, through this one path. Returns the
    status the RUN records.

    A NARROW revise leg (`reviseleg`) closes out the LEG: `status` is the leg's own and rides
    the finish event as `revise_leg`, while the run keeps the verdict its proposing leg recorded
    (status.json, the returned status, no health row) and `result.md` gains the leg's line
    instead of losing the run's summary to it.
    """
    ctx = loop.ctx
    leg = reviseleg.active(loop)
    run_status = reviseleg.run_status(loop, status)
    window = (turnwindow.finished_window(ctx, kind="edit" if leg else "task",
                                         status=status, spent=loop._budget_spent)
              if ctx.depth == 0 else None)
    summary, killed = _settle(loop, status, summary)
    summary = _with_ending_lines(loop, status, summary, leg=leg, authored=authored,
                                 by_abort=abort is not None)
    payload: dict[str, Any] = {"status": run_status, "summary": summary, "authored": authored,
                               **({"budget_window": window} if window is not None else {})}
    if leg:
        payload["revise_leg"] = {"status": status}
    # the run's open CLOSING asks ride the finish, so they reach the person reading what it did
    if asks := closingasks.for_run(ctx):
        payload["closing_asks"] = asks
    if abort is not None:
        payload.update(abort_fields(abort))
    if reply_to:   # the reply targets an earlier message (conversations)
        payload["reply_to"] = reply_to
    if final is not None:   # a conversation reply's own declaration (engine/goals/goals.py)
        payload["final"] = final
        ctx.final = final
    ctx.transcript.event("finish", payload, usage_total=ctx.usage_total(), turns=ctx.turn)
    if ctx.depth == 0 and not leg:   # the run's ending was filed by the leg that ran it
        _log_ending(loop, status, summary, abort)
    loop.final_summary = loop.final_summary or summary
    if ctx.depth == 0:
        _write_records(loop, status, summary, leg=leg, killed=killed)
        ctx.outcome = run_status   # the state folds partial into finished — this keeps it visible
        ctx.finished_window = window
        ctx.write_status(STATE_OF_STATUS.get(run_status, "finished"), question=None)
    return run_status


def _settle(loop: Any, status: str, summary: str) -> tuple[str, int]:
    """Settle what the run left in flight; `(summary, children killed)`.

    Each thing the run could not be shown is said in the SUMMARY, because the run cannot flag
    evidence it never read: a backgrounded action still running or landed unread, sub-workflows
    terminated, and a user message that arrived too late to be delivered.
    """
    ctx = loop.ctx
    summary = normalize_escaped_newlines(summary)
    archival.settle(loop)   # an archive already in flight gets a moment to land
    if unread_note := background.settle(loop):
        summary += "\n" + unread_note
    killed = loop.subruns.kill_all(reason=f"parent run finished ({status})")
    if killed:
        summary += f"\n[{killed} still-running sub-workflow(s) were terminated at run end.]"
    if ctx.depth == 0 and inbox.has_pending_messages(ctx.routine.dir,
                                                     vias=channels.LIVE_MESSAGE_VIAS):
        # Endings the finish gate cannot serve (spent reserved turn, abort, engine failure, a
        # racing message): the message stays queued for the next leg.
        summary += ("\n[A user message arrived as this run ended — it could not be "
                    "delivered this run; it stays queued and opens the next "
                    "run/reply.]")
    return summary, killed


def _with_ending_lines(loop: Any, status: str, summary: str, *, leg: bool, authored: bool,
                       by_abort: bool) -> str:
    """The summary plus what the ending itself adds: the review leg's line, job work carried
    over, and the recipe-revision card — or, on a revise leg, what became of the approved card.

    Before the finish event and the autocommit, so the review leg's notes are committed with
    the run and its recipe revisions join the one card. The card is filed HERE rather than in
    the finish gate, because a spent reserved turn never reaches the gate.
    """
    ctx = loop.ctx
    if ctx.depth == 0 and not leg:   # a revise leg owes no job and proposes no revision
        summary += reviewleg.maybe_run(loop, status, summary, authored=authored,
                                       aborted=by_abort)
        # job work never checkpointed is carried to the next run (engine/jobs/jobops.py)
        summary += jobops.close_out(ctx, status)
        if card := recipeproposal.maybe_propose(ctx, summary):
            summary += ("\n[Recipe revision(s) proposed to the operator — he applies them on "
                        f"the Decisions page ({card}).]")
    if leg:
        # The approved card is consumed by an AUTHORED finish and by nothing else
        # (runs/revise.py): a leg the ENGINE ended never made the edit, so the operator's
        # approval stays on the Decisions page with its lines, and the result says so.
        summary += revise.settle(ctx, authored=authored)
    return summary


def _write_records(loop: Any, status: str, summary: str, *, leg: bool, killed: int) -> None:
    """What a depth-0 ending leaves on disk, in commit order: result.md, the ledger entry, what
    is still owed, the run-end hook's note — then the autocommit that takes them all.
    """
    ctx = loop.ctx
    # What the run PRODUCED, collected once: the footer here and `status.json` (written by the
    # caller) report the same reading.
    produced = deliverables.collect(ctx)
    atomic_write(ctx.run_dir / "result.md",
                 (reviseleg.result_text(ctx.run_dir, summary, status) if leg
                  else summary + "\n") + deliverables.footer(produced))
    # A conversation is not versioned, so its artifacts are snapshotted per reply for rewind
    # (runs/artifact_snapshots.py; a routine has git). Best-effort: never fails a reply.
    if runkind.is_conversation(ctx):
        artifact_snapshots.take(ctx.routine.dir, ctx.run_ts, ctx.turn)
    ledgerentry.record(loop, status, summary)
    if not leg:   # what is still owed, committed with the run that left it owed
        obligations.save(ctx)
    if not leg and recipeproposal.asks_for_revisions(ctx):
        notereads.record(ctx)   # which notes this routine run read
    # the `run-end` hook point: a line left for the next run (`state/notes.md`) is committed
    # with this one
    assist.at_run_end(loop, {"status": status, "killed": killed, "run_id": ctx.run_id})
    autocommit(ctx.routine.dir,   # routines never run git
               f"{ctx.run_id}: recipe revision ({status})" if leg
               else f"{ctx.run_id}: {status}",
               routines_home=ctx.server.routines_home, run_id=ctx.run_id)


def _log_ending(loop: Any, status: str, summary: str,
                abort: abortmark.Abort | None = None) -> None:
    """The health event an ending files, if any.

    `budget_exhausted` is decided by the spent reserved turn, NOT the status: a partial the
    model chose itself is `run_partial`, and a budget-forced run that still finished `ok` files
    `budget_exhausted` too.

    An `ok` ending also files the CORRECTION for any not-ok ending an earlier leg of this run
    left (`rsched/health/correction.py`); the originals stay.
    """
    ctx = loop.ctx
    if loop._finish_reserved:
        event_type = "budget_exhausted"
    elif status == "partial":
        event_type = "run_partial"
    elif status in ("failed", "aborted"):
        event_type = "run_failed"
    else:
        _correct_earlier_endings(ctx, summary)
        return
    # `resource`/`limit` ride as FIELDS so which budget ended the run is filterable
    spent = loop._budget_spent or {}
    log_health_event(ctx.server.routines_home, event_type,
                     routine=ctx.routine.slug, run_id=ctx.run_id,
                     detail=summary[:500],
                     status=status if event_type == "budget_exhausted" else None,
                     resource=spent.get("resource"), limit=spent.get("limit"),
                     # an abort's actor/cause (the reap's vocabulary) and `unseen_s`
                     **(abort_fields(abort) if abort else {}))
    if status == "ok":
        # budget-forced yet ok: the row above stands, and earlier legs are still corrected
        _correct_earlier_endings(ctx, summary)


def _correct_earlier_endings(ctx: RunContext, summary: str) -> None:
    """An `ok` ending supersedes any not-ok ending this same run left on the health stream.

    A resume reuses the run_id, so the run's other records self-correct; the append-only health
    stream needs this explicit row.
    """
    correction.record(ctx.server.routines_home, routine=ctx.routine.slug, run_id=ctx.run_id,
                      summary=summary[:200])


def exit_commands_only(loop: Any) -> str:
    """End a conversation leg woken ONLY to run slash commands, with no model turn.

    The commands already executed in boot and appended their events, so no finish event is
    written and result.md is untouched: the conversation returns to idle and the user keeps the
    speaking turn. The next prose message resumes normally, the command results replayed from
    the transcript.
    """
    loop.ctx.write_status("finished", question=None)
    return "finished"
