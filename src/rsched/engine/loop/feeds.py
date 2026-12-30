"""The turn-boundary message FEEDS: what reaches a live run between two turns.

Injected user messages, slash commands and their results, inbox drains, and the announcements
of children that started or finished — each with the ONE renderer a resume's replay shares, so
a replayed prefix reads exactly like the live one. Everything here runs BETWEEN turns and only
appends to the loop's message list. The signals a run obeys are `control.py`; the control.json
switches are `switches.py`.
"""

from __future__ import annotations

import logging

from rsched.core.schema_guard import validate
from rsched.engine.actions import route
from rsched.engine.actions.actionschema import ACTION_SCHEMA
from rsched.engine.actions.commands import CommandError, parse_command
from rsched.engine.actions.diagnosis import util_rejection_outcome
from rsched.engine.actions.retiredkinds import hint as retired_kind_hint
from rsched.engine.actions.validate import validate_action
from rsched.engine.asks import grantoverlay
from rsched.engine.assists import assist
from rsched.engine.children import child, runtree
from rsched.engine.files import mediaops
from rsched.engine.finish import reviseleg
from rsched.engine.models import refusal
from rsched.engine.observations.render import format_observation, live_observation
from rsched.engine.observations.truncation import truncate
from rsched.engine.reminders import mirror as run_mirror
from rsched.messages import channels, inbox, questions
from rsched.messages.reports import ledger
from rsched.runs import conversations, handback

from . import freightnote
from .control import RunAborted

log = logging.getLogger("rsched.engine.loop.feeds")


def inject_user_message(loop, m: dict) -> None:
    """Append ONE inbox message to the conversation as a visible mid-run injection,
    auto-attaching image/PDF media the main endpoint can show — the single place the
    injected-message shape is built (turn-boundary drain and boot-drain alike). A
    message flagged `command` is not prose for the model: it is a user-authored ACTION
    and executes instead. One carrying a `refusal_flag` is preceded by that flag's
    `refusal` event — a record for the reader; the model reads only the message.
    """
    if m.get("command"):
        run_user_command(loop, m)
        return
    ctx = loop.ctx
    if isinstance(m.get("refusal_flag"), dict):
        # the operator flagged the reply as a refusal and re-sent it: the record goes down first
        refusal.record_operator_flag(ctx, m["refusal_flag"])
    # The event carries ALL attachment rels (the UI renders them) and the DELIVERY CHANNEL
    # (`via`, `source`), so a transcript reader can tell who spoke — the operator, or e.g. the
    # escalation ladder's `oversight` channel.
    ctx.transcript.event("user_injection", {
        "text": m["text"],
        **({"via": str(m["via"])} if m.get("via") else {}),
        **({"source": str(m["source"])} if m.get("source") else {}),
        **({"report": True} if m.get("report") else {}),
        # a hand-back's facts (which child, which files) — the chat renders them as a card
        **({"handback": m["handback"]} if isinstance(m.get("handback"), dict) else {}),
        **({"attachments": m["attachments"]} if m.get("attachments") else {})})
    if channels.user_authored(str(m.get("via") or "")):
        # `user_replies` is "has the user spoken"; machine deliveries are told apart by CHANNEL.
        ctx.user_replies += 1
    msg: dict = {"role": "user",
                 "content": channels.injected_message(m["text"], report=bool(m.get("report")),
                                                      via=str(m.get("via") or ""))}
    if m.get("attachments") and (media := mediaops.media_from_paths(ctx, m["attachments"])):
        msg["media"] = media
    loop.messages.append(msg)
    # An injection is one configuration of a hook, mirrored AFTER the message is in the
    # conversation, so the row records a delivery and not an intent.
    run_mirror.injection_delivered(loop, m)


def command_message(text: str, obs: dict, ctx=None) -> str:
    """One rendering for a slash command AND its result — the single message the live path
    appends, and the single message a replay must rebuild from the injection + observation
    pair it was recorded as. Only the live path passes `ctx`: a renderer defect is recorded
    once, when it happens, never again on each replay (`observations.floor`).
    """
    return ("USER COMMAND (the user executed this action directly):\n"
            f"{text}\n{render_command_result(obs, ctx)}")


def render_command_result(obs: dict, ctx=None) -> str:
    """One rendering for a slash command's outcome — live (run_user_command) and replayed
    (history.replay_messages) prompts must read identically.
    """
    if obs.get("kind") == "user_command":
        return f"COMMAND ERROR: {obs.get('error')}"
    return format_observation(obs) if ctx is None else live_observation(obs, ctx)


def run_user_command(loop, m: dict) -> None:
    """Execute ONE user-authored action (a chat slash command) at the turn boundary —
    the model action's exact path (parse → schema validate → validate_action against the
    same workflow tools ∩ capabilities → route.dispatch_action) minus the model, so it
    costs no turn. The observation lands in the transcript AND the message list; a failure
    becomes a teaching observation instead of killing the run.

    It routes through the model's table, not `executor.dispatch`, so the secret-exposure
    gate holds: typing a command is not a decision about exposure.
    """
    ctx = loop.ctx
    text = str(m.get("text") or "")
    ctx.transcript.event("user_injection", {"text": text, "command": True})
    ctx.user_replies += 1       # typing an action is the user speaking, like any message
    try:
        action = parse_command(text)
        problems = (validate(action, ACTION_SCHEMA)
                    or validate_action(action, allowed_kinds=loop.allowed_tools,
                                       grants=loop.grants))
        if problems:
            # per-util telemetry: user slash commands hit the same gates as model actions
            # and count the same way (a denied call never reaches the executor)
            counted = util_rejection_outcome(action, allowed_kinds=loop.allowed_tools,
                                             grants=loop.grants)
            if counted is not None:
                ctx.count_util(*counted)
            raise CommandError("; ".join([*problems,
                                          *filter(None, [retired_kind_hint(action)])]))
        obs = route.dispatch_action(loop, action, ctx)
    except CommandError as exc:
        obs = {"kind": "user_command", "error": str(exc)}
    except RunAborted:
        raise           # the exposure gate's ask can be ended by an abort — control flow
    except Exception as exc:  # a failing command must never kill the run
        log.exception("slash command %r failed", text[:80])
        obs = {"kind": "user_command", "error": f"command failed: {exc}"}
    ctx.transcript.event("observation", {**obs, "user_command": True})
    msg: dict = {"role": "user", "content": command_message(text, obs, ctx)}
    if obs.get("media"):  # a /view_image the model can show natively
        msg["media"] = obs["media"]
    loop.messages.append(msg)
    # a command is a real, observed action — it grounds a later model finish (the
    # fabrication guard rejects a finish only when NOTHING has been executed this run)
    loop.executed_actions += 1
    ctx.write_status()


def drain_injections(loop) -> None:
    """Feed mid-run messages from the inbox in. A CHILD drains only its run-tree hooks
    (`runtree.drain_child`); the operator's channels are the root run's, by design.
    """
    ctx = loop.ctx
    if ctx.depth > 0:
        runtree.drain_child(loop)
        return
    # An answer to a DEFERRED question THIS run filed reaches it while it is alive. Otherwise
    # the turn boundary drains only the LIVE set (the user talking to this run, a detached
    # task's result); queued freight is for the routine's NEXT run's boot, by design.
    # The narrow revise leg takes none of them: it may act on nothing but its approved edit
    # list, so consuming an answer there destroys it (`reviseleg.consumes_answers`).
    pairs = (questions.collect_deferred_answers(ctx.routine.dir, loop.consumed_dir,
                                            own_run_ts=ctx.run_ts if loop.resume else None)
             if reviseleg.consumes_answers(loop) else [])
    if pairs:
        # An ACCESS-REQUEST decision's GRANT is applied BEFORE the text is injected, so its
        # "usable now" is true from the very next action.
        grantoverlay.apply_deferred_decisions(loop, pairs)
    # The verdicts riding an answer, in one order shared with the boot digest.
    for qa in pairs:
        extra = questions.verdict_lines(qa)
        rels = [str(r) for r in qa.get("attachments") or []]
        # the files the operator answered WITH travel as a message's do: named in the words by
        # the one attachment block, and handed to the model as SIGHT by the injection itself
        inject_user_message(loop, {"text": f"ANSWER to your deferred question "
                                           f"“{qa['question']}”:\n{qa['answer']}{extra}"
                                           f"{conversations.attachment_note(rels)}",
                                   **({"attachments": rels} if rels else {})})
    drained = inbox.drain_messages(ctx.routine.dir, loop.consumed_dir,
                                   vias=channels.LIVE_MESSAGE_VIAS)
    for m in drained:
        inject_user_message(loop, m)
    # an INTERVENTION: the person said something while the run worked — a quality signal
    # (engine/finish/runrecord.py), unlike the message that opens a leg (boot) or an answer it asked
    # for
    ctx.interventions += sum(1 for m in drained if not m.get("command")
                             and channels.user_authored(str(m.get("via") or "")))
    ctx.reports_open += ledger.stamp_delivered(
        ctx.server.routines_home, drained, run_id=ctx.run_id)
    # What this run may NOT consume is NAMED here (never delivered), so it is not read as lost.
    freightnote.at_boundary(loop)


def child_finished_message(*, mode: str, n: int, label: str, workflow: str, status: str,
                           turns: int, summary: str, collected: tuple = ()) -> str:
    """The one wording for a child-exit notification — used live by
    announce_finished_children AND by history.replay_messages when it reconstitutes an
    announcement from a `child_end` event, so a resumed prompt reads like the live one.

    ONE headline for every mode; only the follow-on differs (a sequential child's result feeds
    the next one). `collected` names the deliverables the engine copied up, rendered by
    `handback.text`, which every hand-back shares.
    """
    head, _ = truncate(summary, cap=4000)
    return handback.text(
        headline=child.finished_headline(mode=mode, n=n, label=label, status=status,
                                         turns=turns, workflow=workflow),
        summary=head, paths=collected,
        follow_on=("Fold this result into your next child run's brief, or finish."
                   if mode == child.SEQUENTIAL else ""))


def announce_finished_children(loop) -> None:
    """Turn-boundary notification: children that exited since the last boundary — the
    "child finished" hook. One `CHILD RUN FINISHED` headline for every mode; a SEQUENTIAL
    child's completion additionally prompts result-forwarding, a PARALLEL one is
    informational (engine/children/child.py, pinned in the docs).
    """
    for sub in loop.children.take_finished_unannounced():
        loop.messages.append({"role": "user", "content": child_finished_message(
            mode=sub.mode, n=sub.n, label=sub.label, workflow=sub.workflow,
            status=sub.status, turns=sub.ctx.turn, summary=sub.summary,
            collected=sub.collected_paths)})
        # …and the `child-exit` hook point (engine/assists/points.py), fired AFTER the hand-back is
        # in the prompt so a rule's line reads as commentary on something the model can see.
        assist.at_child_exit(loop, {"mode": sub.mode, "n": sub.n, "label": sub.label,
                                    "workflow": sub.workflow, "status": sub.status,
                                    "turns": sub.ctx.turn, "summary": sub.summary})


def announce_started_children(loop) -> None:
    """The `spawn` hook point (engine/assists/points.py) — `child-exit`'s twin at the other end of a
    child's life, fired once per child at the first boundary after it started.

    No message of its own (the child's start observation is already in the prompt): the fire site
    only. The `brief` is read off the child's loop, which IS the record of what it was asked.
    """
    for sub in loop.children.children.values():
        if sub.announced_start:
            continue
        sub.announced_start = True
        assist.at_spawn(loop, {"mode": sub.mode, "n": sub.n, "label": sub.label,
                               "workflow": sub.workflow,
                               "brief": getattr(sub.loop, "instruction", "")})
