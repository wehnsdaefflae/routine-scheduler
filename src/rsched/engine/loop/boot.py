"""Compose a leg's FIRST message list — a fresh kickoff, or a resume that rehydrates the prior
transcript. Called once per leg by `EngineLoop.run`.

`boot` writes the order down: what is queued for the run is drained and digested, the system
prompt composed (`engine/prompt/composer.py`), then either `_kickoff` or `_resume`, and last
whatever arrived while boot ran. A resumed leg consumes only what is addressed to IT;
everything else waits for the next FRESH run.
"""

from __future__ import annotations

from rsched.core.paths import read_json
from rsched.engine.asks import dialog, grantoverlay
from rsched.engine.children import orphans as orphan_dirs
from rsched.engine.files import mediaops
from rsched.engine.finish import recipeproposal, reviseleg
from rsched.engine.finish.donothing import grounding_from
from rsched.engine.goals import goals, obligations
from rsched.engine.jobs import ledger as job_ledger
from rsched.engine.prompt import floor, gate_digest, segments
from rsched.engine.prompt.composer import join_sections, kickoff_message, system_sections
from rsched.engine.prompt.digest import state_digest
from rsched.fleet import sharedstores
from rsched.library import rules
from rsched.messages import channels, inbox, questions
from rsched.messages.reports import ledger
from rsched.runs import rewind, runkind
from rsched.runs.transcript import read_events
from rsched.setup.remedies import surface_lines
from rsched.setup.surface import BOOT_SEVERITIES, routine_surface

from . import enginenote, freightnote, guardscope, history, unknownoutcome
from .feeds import inject_user_message, run_user_command

_CHILD_DIGEST = "(child run — no routine state digest; everything you need is in the instruction)"

#: What an authored finish's follow-up leg is told. Re-authored every leg, never replayed.
_FOLLOW_UP = ("this run already ENDED (status {status}) — the conversation "
              "continues in place; the user's message follows. This is a follow-up, "
              "NOT a new run: do not restart the workflow and do not redo work that is "
              "already done. Respond to the user's message — do new work only if it asks "
              "for some — then finish again with an updated summary (the previous result "
              "plus what this follow-up changed). Anything left open waits for the user's "
              "next reply in this same conversation — never hand it to a 'next run'.")


def boot(loop) -> None:
    """Build `loop.messages` for this leg and leave the run `running`."""
    ctx = loop.ctx
    resuming = loop.resume and ctx.depth == 0
    if resuming:
        _reseed_counters(ctx)   # BEFORE the first status write overwrites the prior leg's
    ctx.write_status("starting")
    # what this run has done so far — read before the digest, which names the goals it left
    events = read_events(ctx.run_dir / "transcript.jsonl", 0)[0] if resuming else []
    # An action killed before its observation is answered on the record HERE, before anything
    # reads `events` (a no-op on a fresh boot).
    unknownoutcome.record(ctx, events)
    if ctx.depth == 0:
        msgs, digest, answer_files = _drain_and_digest(loop, events, resuming=resuming)
    else:
        msgs, digest, answer_files = [], _CHILD_DIGEST, []
    # queued slash commands EXECUTE at boot; only prose becomes MESSAGES sections, and an
    # addressed report gets its own section rather than reading as the user speaking
    prose = [] if resuming else [m for m in msgs if not m.get("command")]
    sections = system_sections(ctx, loop.workflow_body, loop.instruction, digest,
                               [m["text"] for m in prose if not m.get("report")],
                               allowed_kinds=loop.allowed_tools,
                               report_msgs=[m["text"] for m in prose if m.get("report")])
    # what each always-on section weighs, plus its text once per leg beside the transcript
    ctx.prompt_chars, ctx.prompt_segments = segments.note_sections(ctx, sections)
    system = {"role": "system", "content": join_sections(sections)}
    if resuming:
        _resume(loop, system, events, msgs)
    else:
        _kickoff(loop, system, msgs, prose)
    # the pictures an answer came with, for either leg: its words are already in the digest
    attach_answer_media(loop, answer_files)
    if ctx.depth == 0:
        # Absorb messages that landed WHILE boot ran (rapid slash commands) so this leg handles
        # them all; a prose straggler upgrades the leg to a reply (loop.run's command-only gate).
        while extra := inbox.drain_messages(
                ctx.routine.dir, loop.consumed_dir,
                vias=channels.LIVE_MESSAGE_VIAS if resuming else None):
            _ingest(loop, extra, resuming=True)
        _setup_gap_note(loop)     # fresh boot AND resume: the library may have moved between
        # A prompt already over the model's window gets a HARD COMPACTION that states the
        # loss — never a refusal, never raising.
        floor.check(loop)
    ctx.write_status("running")


def _reseed_counters(ctx) -> None:
    """status.json still holds the prior leg's cumulative counters: put them back on the
    context, so they stay cumulative like `usage_base`.
    """
    prior = read_json(ctx.run_dir / "status.json")
    if isinstance(prior, dict):
        for attr, val in history.prior_counters(prior).items():
            setattr(ctx, attr, val)


def _drain_and_digest(loop, events: list[dict], *,
                      resuming: bool) -> tuple[list[dict], str, list[str]]:
    """Consume what is queued for this leg and compose the state digest that names it:
    `(the drained inbox messages, the digest, the files the answers came with)`. Root runs only.
    The files are the caller's to SHOW (`attach_answer_media`); the digest already names them.

    A RESUMED leg takes only the user's messages, a detached task's result and answers to its
    OWN questions. The narrow revise leg takes no answers at all: it may act on nothing but its
    approved edit list, so consuming one there marks it read by the one leg unable to act on it.
    """
    ctx = loop.ctx
    deferred_qa = (questions.collect_deferred_answers(
        ctx.routine.dir, loop.consumed_dir, own_run_ts=ctx.run_ts if resuming else None)
        if reviseleg.consumes_answers(loop) else [])
    # The files THIS leg consumed an answer with, taken before the resume path below folds in the
    # answers an earlier leg already consumed: those were shown to that leg, and showing them
    # again every resume would re-attach the same bytes.
    answer_files = [str(r) for qa in deferred_qa for r in qa.get("attachments") or []]
    # Access decisions made between runs seed THIS run's grant overlay before the prompt is
    # composed (the live twin is feeds.drain_injections).
    grantoverlay.apply_deferred_decisions(loop, deferred_qa)
    open_qs = questions.open_questions(ctx.routine.dir)
    msgs = inbox.drain_messages(ctx.routine.dir, loop.consumed_dir,
                                vias=channels.LIVE_MESSAGE_VIAS if resuming else None)
    ctx.reports_open += ledger.stamp_delivered(ctx.server.routines_home, msgs, run_id=ctx.run_id)
    # what is STILL queued is what the digest will name: the boundary clock counts it said
    freightnote.seed(loop)
    # shared-store notes for this routine — read and DELETED: delivered exactly once
    store_notes = sharedstores.drain(ctx.server.routines_home, ctx.routine.slug,
                                     list(ctx.routine.fs_write_roots))
    jobs_section = job_ledger.boot(ctx)   # the job ledger, read before the digest that names it
    # GOALS: carried obligations + the brief on a fresh routine run; the transcript's last
    # word on a resumed one (a conversation's outlive every reply)
    ctx.goals = goals.replay(events, ctx.brief, carried=(
        [] if runkind.is_conversation(ctx) else obligations.carried(ctx.routine.dir)))
    # an answer given between runs is the person SPEAKING to this run: an `answer` event, so
    # a goal may quote it
    for qa in deferred_qa:
        ctx.transcript.event("answer", {"qid": qa.get("qid", ""), "text": qa["answer"],
                                        "source": "deferred", "question": qa["question"]})
    if resuming:
        # …and the ones an EARLIER leg already consumed: their words reached the model through
        # that leg's digest alone, which this one recomposes with the files gone. Recovered,
        # never re-recorded — a second event would make one answer read as two.
        said = {qa.get("qid") for qa in deferred_qa}
        deferred_qa = [qa for qa in history.consumed_answers(events)
                       if qa["qid"] not in said] + deferred_qa
    digest = state_digest(ctx.routine.dir, deferred_qa, open_qs,
                          held_rules=rules.when_lines(ctx.server.rules_home,
                                                      list(ctx.routine.rules)),
                          store_notes=store_notes, goals=ctx.goals,
                          conversation=runkind.is_conversation(ctx),
                          jobs_section=jobs_section,
                          # which recipe-revision ask (make the edit / propose it)…
                          recipe_unlocked=bool(getattr(ctx.grants, "recipe_unlocked", False)),
                          # …and whether at all — the predicate the card seam reads too
                          recipe_ask=recipeproposal.asks_for_revisions(ctx))
    # the NEXT fire's checks (`next_gate`)
    return msgs, digest + gate_digest.block(ctx), answer_files


def attach_answer_media(loop, rels: list[str]) -> None:
    """Hand the model the FILES an answer came with — a photograph of the thing the question was
    about (`web/questions/attaching.py`).

    The words and the paths already travel: the digest's ANSWERS block quotes each answer and
    its attachment block names its files, exactly as `attach_first_message_media`'s do. What
    this adds is SIGHT, through the same helper, which skips whatever this model cannot be
    shown. One message for the leg, after the kickoff or the replay, so it reads as commentary
    on answers the model can already see quoted. The mid-run twin is
    `feeds.drain_injections`, where the injection itself carries the media.
    """
    ctx = loop.ctx
    if ctx.depth > 0 or not rels:
        return
    media = mediaops.media_from_paths(ctx, rels)
    if not media:
        return
    loop.messages.append({
        "role": "user",
        "content": "THE FILES THAT CAME WITH THE ANSWERS ABOVE (the user attached them to a "
                   "decision; they are shown to you here and listed in the digest):\n"
                   + "\n".join(f"- {rel}" for rel in rels),
        "media": media})


def _kickoff(loop, system: dict, msgs: list[dict], prose: list[dict]) -> None:
    """A FRESH leg: the system prompt and the kickoff message.

    Boot-drained prose rides the MESSAGES section AND is a transcript event (`boot` marker), so
    the renderer shows it and a resume replays it. The channel rides along: goal grounding must
    tell an addressed report from the person speaking.
    """
    ctx = loop.ctx
    for m in prose:
        ctx.transcript.event("user_injection", {
            "text": m["text"], "boot": True,
            **({"via": str(m["via"])} if m.get("via") else {}),
            # a hand-back's facts, for the chat's hand-back card (messages/inbox.py)
            **({"handback": m["handback"]} if isinstance(m.get("handback"), dict) else {}),
            **({"report": True} if m.get("report") else {})})
    kickoff = {"role": "user", "content": kickoff_message(ctx) + loop.util_reminder}
    attach_first_message_media(loop, kickoff, prose)
    loop.messages = [system, kickoff]
    _ingest(loop, msgs, resuming=False)  # commands execute; prose is already in the prompt


def _resume(loop, system: dict, events: list[dict], msgs: list[dict]) -> None:
    """A RESUMED leg: the replayed conversation, everything a fresh context would otherwise
    forget, and the engine note that frames the leg.
    """
    ctx = loop.ctx
    replayed, last_turn, records = history.replay_messages(events)
    loop.messages = [system, *replayed]
    loop.turn_records = records
    ctx.turn = last_turn
    # the live phase: the last phased action's stamp
    ctx.phase = next((str(e["phase"]) for e in reversed(events) if e.get("phase")), "")
    # write_file's grounding set — a file an earlier leg read stays overwritable
    history.rehydrate_seen_paths(ctx, events)
    ctx.budget_base_turn = last_turn        # a fresh budget window from the resume point
    ctx.usage_base = history.prior_usage(events)   # reporting stays cumulative all the same
    # replayed observations ground the fabrication guard (minus held actions and
    # `do_nothing`), plus the KINDS behind that count for the claim guard
    loop.executed_actions, loop.executed_kinds = grounding_from(events)
    guardscope.rebuild(loop, events)   # the once-only guards, spent for the rest of the scope
    # …and open ask-back records, so a re-submission in this leg supersedes them
    dialog.rebuild_dialogs(loop, events)
    # Children RUNNING at the interruption are dead: mark each aborted (an honest tree, no
    # re-detection) and tell the model, or it would `wait` forever for them.
    orphans = history.orphaned_children(events)
    _mark_orphans_dead(ctx, orphans)
    if orphans:
        # names each child's work still on disk under sub/<n>/
        enginenote.append(loop, orphan_dirs.resume_note(ctx.run_dir, orphans), replay=False)
    fin = next((e for e in reversed(events) if e.get("type") == "finish"), None)
    fin_payload = (fin.get("payload") or {}) if fin else {}
    # an authored finish means the model handed the speaker turn back to the user — a
    # command-only resume then keeps the turn with the user (loop.run's gate)
    loop.leg_after_authored = bool(fin_payload.get("authored"))
    # The framing note. replay=False: boot re-authors it every leg, so a replayed copy would
    # stack.
    if reviseleg.active(loop):   # an approved recipe-revision card: an edit, not a run
        framing = reviseleg.boot(loop, fin_payload)
    elif fin_payload.get("authored"):
        # the model itself concluded this run: a follow-up, not crash recovery
        framing = _FOLLOW_UP.format(status=fin_payload.get("status", "?"))
    else:
        # depends on whether anything is above, and on whether its last turn landed at all
        framing = rewind.resume_framing(replayed, history.unaccepted_replies(events))
    enginenote.append(loop, framing, replay=False)
    if loop.util_reminder:   # one-shot, on the resume note (the kickoff's counterpart)
        loop.messages[-1] = {"role": "user",
                             "content": loop.messages[-1]["content"] + loop.util_reminder}
    _ingest(loop, msgs, resuming=True)   # commands execute; prose injects after the note


def _mark_orphans_dead(ctx, orphans: list[dict]) -> None:
    """Record every child that did not survive the interruption, with WHAT IT SPENT.

    The payload shape is `manager._collect`'s, so every `child_end` consumer reads one shape.
    Spend and turns come from the child's OWN transcript (`children/orphans.py`): an uncollected
    child was never folded into the parent's counter. What the disk records, never an estimate
    — `{}` means "nothing recorded there".
    """
    for o in orphans:
        child_dir = ctx.run_dir / "sub" / str(o["n"])
        spent = orphan_dirs.spend_reached(child_dir)
        if spent:
            ctx.add_usage(spent)
        ctx.transcript.event("child_end", {
            "n": o["n"], "label": o["label"], "workflow": o.get("workflow", ""),
            "mode": o["mode"], "status": "aborted",
            "summary": "did not survive the run's interruption",
            "turns": orphan_dirs.turns_reached(child_dir), "usage": spent})


def _setup_gap_note(loop) -> None:
    """Tell the run what its setup is MISSING, before turn one, so it does not spend turns
    discovering a gap.

    Advisory only: a broken library or unreadable store yields no note rather than a dead run.
    """
    ctx = loop.ctx
    if ctx.depth > 0:                # a child inherits its parent's resources, not its config
        return
    try:
        surface = routine_surface(ctx.server, ctx.routine)
        # the routine's OWN declaration rows (outcome) fail no call and no run can close them
        surface["nodes"] = [n for n in surface["nodes"] if not n["source"].get("recipe")]
        lines = surface_lines(surface, BOOT_SEVERITIES)
    except (OSError, ValueError, AttributeError):
        return
    if not lines:
        return
    body = "\n".join(f"- {ln}" for ln in lines)
    note = ("this routine's setup has gaps its own config cannot close. Plan "
            "around them — do not spend turns discovering them.\n" + body
            + "\nFAIL means the call will be rejected or fail outright; WARN means it will "
              "stop to ask you. Report anything that blocks the task in your finish summary "
              "so the user can grant it.")
    # replay=False: re-authored every leg, so a replayed copy would be a stale duplicate
    enginenote.append(loop, note, replay=False)


def _ingest(loop, msgs: list[dict], *, resuming: bool) -> None:
    """Route each boot-drained message and flag the leg: a slash command EXECUTES (no model
    turn), prose becomes a visible injection (resume) or is already in the prompt (fresh).
    `leg_commands`/`leg_prose` let loop.run tell a command-only wake (execute, stay idle)
    from one that owes the user a reply.
    """
    for m in msgs:
        if m.get("command"):
            run_user_command(loop, m)
            loop.leg_commands = True
        else:
            if resuming:
                inject_user_message(loop, m)
            loop.leg_prose = True


def attach_first_message_media(loop, kickoff: dict, msgs: list[dict] | None = None) -> None:
    """Auto-attach the image/PDF files the user's OPENING words carried to the kickoff, so the
    run's FIRST action can act on a file instead of spending a turn discovering it.

    Two doors arrive here, and both are the user's first words to this run: a conversation
    records its first message's attachments in state/pending-media.json, and a routine's
    boot-drained inbox messages carry their rels on the record itself (messages/inbox.py). The
    PATHS already travel in the MESSAGES section, so what this adds is SIGHT. The mid-run twin
    is feeds.inject_user_message; both turn rels into media through the one helper,
    mediaops.media_from_paths, which skips whatever this model cannot be shown.
    """
    ctx = loop.ctx
    if ctx.depth > 0:
        return
    pend = ctx.routine.dir / "state" / "pending-media.json"
    data = read_json(pend)
    pending = data.get("attachments") if isinstance(data, dict) else None
    rels = [str(r) for r in pending or []]
    for m in msgs or []:
        rels += [str(r) for r in m.get("attachments") or []]
    if rels and (media := mediaops.media_from_paths(ctx, rels)):
        kickoff["media"] = media
    if pend.exists():
        try:
            pend.unlink()
        except OSError:
            pass
