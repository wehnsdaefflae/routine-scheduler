"""What the `remind` and `remind_feedback` side fields DO: add, revise, delete or curate a
reminder, and label the outcome of a fire.

Both ride ANY action at no turn cost, so a realisation is recorded on the turn it happens. Every
op answers with a note the observation carries, never an exception: a refused op is not a failed
turn. A write to the shared store binds every routine, so the user approves it unless the dial
says otherwise.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from rsched.engine.asks.dialog import still_pending
from rsched.engine.asks.protocol import handle_ask
from rsched.engine.asks.replies import is_approval
from rsched.engine.assists import holdlabels
from rsched.engine.observations.asks import dialog_reply
from rsched.reminders import curated, store
from rsched.reminders.store import LABEL_HELP, Reminder

from . import mirror, write
from .fields import clipped, feedback_entries, replay_key

if TYPE_CHECKING:
    from rsched.engine.loop.loop import EngineLoop


def apply_ops(loop: EngineLoop, action: dict, poll_s: float, *, replayable: bool = False) -> str:
    """Apply this action's `remind` / `remind_feedback` fields and return the ENGINE NOTE the
    observation carries — "" when the action had neither.

    Applied AFTER the interception check, so a reminder cannot hold the action it rode in on.

    `replayable` marks a call site the engine re-drives with the same fields (the finish gate
    hands the same finish back): each field's payload is then applied at most once per guard
    scope, or a deferred finish would label one hold several times. Keyed per FIELD because an
    asked-back op was not applied, so its key is withdrawn and it applies on re-send.
    """
    state = loop.reminders
    state.asked_back = False     # set by `_approve_global`, read by the finish gate
    carried = {f: action[f] for f in ("remind_feedback", "remind") if action.get(f)}
    if replayable and carried:
        carried = {f: v for f, v in carried.items() if replay_key(f, v) not in state.replayed}
        if not carried:
            return ""
        state.replayed.update(replay_key(f, v) for f, v in carried.items())
    notes = [holdlabels.apply(loop, entry, _apply_feedback)
             for entry in feedback_entries(carried.get("remind_feedback")) if entry]
    if "remind" in carried:
        op, notice = clipped(carried["remind"])
        notes += [_apply_op(loop, op, poll_s), notice]
        if state.asked_back:     # nothing was applied, so the re-sent op is no replay
            state.replayed.discard(replay_key("remind", carried["remind"]))
    notes.append(_label_nudge(loop, action))
    lines = [n for n in notes if n]
    return ("\n" + "\n".join(f"[REMINDERS: {n}]" for n in lines)) if lines else ""


def _label_nudge(loop: EngineLoop, action: dict) -> str:
    """Ask ONCE for a label a fire is still owed, `layer.NUDGE_AFTER` turns after it.

    Never a hard requirement: rejecting an action over a bookkeeping field would block the work.
    What stays unlabelled shows as `fires` minus labels.
    """
    state = loop.reminders
    if not state.unlabelled:
        return ""
    if written := action.get("remind_feedback"):
        labelled = {str(e.get("id") or "") for e in feedback_entries(written)
                    if isinstance(e, dict)}
        state.unlabelled = [rid for rid in state.unlabelled if rid not in labelled]
        return ""
    state.nudge_in -= 1
    if state.nudge_in > 0:
        return ""
    owed = ", ".join(state.unlabelled)
    state.unlabelled = []
    return (f"{owed} fired and is STILL unlabelled — carry remind_feedback now that you know "
            f"how it turned out ({LABEL_HELP}). An unlabelled fire is a turn spent for no "
            "evidence, and the pattern cannot be tuned without it")


def _apply_feedback(loop: EngineLoop, fb: dict) -> str:
    """Record one label — for a hold of this reminder, in this run, not labelled yet. A label
    with no hold behind it is evidence about nothing.
    """
    rid = str(fb.get("id") or "")
    label = str(fb.get("label") or "")
    target = store.find(loop.reminders.live, rid)
    if target is None:
        return (f"no reminder {rid!r} is live for this run, so the {label!r} label was not "
                "recorded — the ids are in the hold you are answering")
    if not loop.reminders.settle_label(rid):
        return (f"no hold of {rid} in this run is waiting for a label, so the {label!r} label "
                "was not recorded — a label answers one hold, once")
    tally = store.record(loop.ctx.routine.dir, target, label)
    loop.reminders.update(target, stats=tally)
    counts = " / ".join(f"{n} {f}" for f in store.LABELS if (n := tally.get(f)))
    note = f"{rid} labelled {label} ({tally.get('fires', 0)} fires: {counts or 'none labelled'})"
    return note + _apply_disposition(loop, target, fb.get("disposition"))


def _apply_disposition(loop: EngineLoop, target: Reminder, disposition: object) -> str:
    """The TARGET's say over a hook ANOTHER routine set on it, applied at the fire.

    `remove` also records the refusal so the owner cannot set the pattern again. A disposition
    on the routine's OWN reminder is refused — that is a `remind` op's job.
    """
    if disposition is None:
        return ""
    if not target.foreign:
        return (f"; no disposition applied — {target.id} is your own reminder, not one another "
                "routine set on you: revise or delete it with a `remind` op")
    applied = write.dispose(loop, target, str(disposition))
    if not applied:
        return f"; no disposition applied — {target.id} is no longer in your store"
    if applied == "remove":
        loop.reminders.drop(target.id)
        return (f"; REMOVED (set by {target.owner}) — it fires no more and {target.owner} cannot "
                "set that pattern on you again")
    if applied == store.MUTE:
        loop.reminders.drop(target.id)
        return f"; MUTED for the rest of this run (set by {target.owner}, who still sees it)"
    loop.reminders.update(target, disposition=applied)
    return f"; kept (set by {target.owner})"


def _resolve_target(loop: EngineLoop, op: dict, rid: str) -> Reminder | str:
    """The reminder a `revise` or `delete` names — the live set first, the SHARED STORE second.

    A `reach: listed` global row is in no non-listing routine's live set, yet a curator must be
    able to name it: reach decides when a row FIRES, not who may curate it. The fallback runs
    only when the op NAMES `scope: global`; every authority check still runs on the result.

    Returns the reminder, or the refusal note; the two misses stay textually distinct.
    """
    verb = str(op.get("op") or "")
    if (target := store.find(loop.reminders.live, rid)) is not None:
        return target
    if str(op.get("scope") or "") == "global":
        home = loop.ctx.server.reminders_home
        try:
            shared = curated.load_global(home)
        except OSError:
            shared = []
        if (target := store.find(shared, rid)) is not None:
            return target
        return (f"no reminder {rid!r} is in the shared store — nothing was {verb}d; the "
                "curated ids are the Library tab's reminder rows (a global row this routine "
                "does not list never appears in a hold)")
    return (f"no reminder {rid!r} is live for this run — nothing was {verb}d; the live ids are "
            "in the holds you have seen. If it is a CURATED row this routine does not list, "
            "name `scope: global` and it is resolved against the shared store")


def _delete(loop: EngineLoop, target: Reminder) -> str:
    """Delete one row the dial has cleared — the note the run reads."""
    if not write.remove(loop, target):
        return (f"{target.id} was NOT deleted — its file in the library could not be removed, so "
                "it is still in force")
    if target.scope == "global":
        write.commit(loop, f"delete reminder {target.id}", target)
    return f"{target.id} deleted ({target.scope})"


def _apply_op(loop: EngineLoop, op: dict, poll_s: float) -> str:
    """One `remind` op, routed by its verb and whose row it names — the note the run reads."""
    verb = str(op.get("op") or "")
    scope = str(op.get("scope") or "local")
    if verb == "add":
        return _add(loop, op, scope, poll_s)
    rid = str(op.get("id") or "")
    if (foreign := str(op.get("target") or "")) or verb == "dead":
        return write.curate(loop, op, foreign, rid, verb)
    if isinstance(target := _resolve_target(loop, op, rid), str):
        return target
    if scope != target.scope and op.get("scope") is not None:
        return (f"{rid} is a {target.scope} reminder and a {verb} cannot move it — to promote a "
                "proven local reminder, `add` it with scope global (its evidence is per-routine "
                "and starts fresh there), then delete the local one")
    # Ask the dial again about the TARGET's scope: the write gate asked about the op's (default
    # local), so a `local` routine could otherwise rewrite a curated reminder.
    if (grants := loop.ctx.grants) is not None and (
            denial := grants.reminder_denial(target.scope)):
        return f"{rid} is a {target.scope} reminder, so nothing was {verb}d — {denial}"
    if target.scope == "global" and (gate := _approve_global(loop, verb, target, op, poll_s)):
        return gate
    if verb == "delete":
        return _delete(loop, target)
    revised = loop.reminders.update(
        target, regex=str(op.get("regex") or target.regex),
        description=str(op.get("description") or target.description),
        reach=str(op.get("reach") or target.reach),
        kind=store.read_kind(op["kind"]) if op.get("kind") else target.kind)
    write.persist(loop, revised, f"revise reminder {rid}")
    return (f"{rid} revised ({target.scope}, {revised.kind}) — now /{revised.regex}/ "
            f"{revised.description}")


def _set_for_other(loop: EngineLoop, op: dict, target: str) -> str:
    """Set a hook in ANOTHER routine's store — the note the run reads back.

    It lands in the target's local store and the TARGET disposes of it on a fire; it never
    joins this run's live set. A refusal (the target's cap, a held or removed pattern) comes
    back as the note, not an exception — a refused hook is not a failed turn.
    """
    ctx = loop.ctx
    if ctx.depth > 0:
        return ("sub-workflows cannot set a hook on another routine — it binds a run nobody in "
                "this tree supervises; name it in your summary instead")
    target_dir = Path(ctx.server.routines_home) / target
    if not target_dir.is_dir():
        return f"no routine '{target}' is installed — nothing was set"
    try:
        hook = store.set_for(target_dir, regex=str(op["regex"]),
                             description=str(op["description"]),
                             kind=store.read_kind(op.get("kind")), owner=ctx.routine.slug,
                             run_ts=ctx.run_ts)
    except store.ReminderWriteError as exc:
        return str(exc)
    mirror.reminder_written(loop, hook, target=target)
    return (f"set {hook.id} on {target} ({hook.kind}) — /{hook.regex}/ fires in ITS runs from "
            f"its next one on, and {target} decides on each fire whether to keep, mute or "
            "remove it; you cannot revise or delete it")


def _add(loop: EngineLoop, op: dict, scope: str, poll_s: float) -> str:
    """Add a reminder to this routine's store or the shared one, live from the next turn on."""
    if target := str(op.get("target") or ""):
        return _set_for_other(loop, op, target)
    ctx, live = loop.ctx, loop.reminders.live
    local = [r for r in live if r.scope == "local"]
    if scope == "local" and len(local) >= store.MAX_LOCAL:
        return (f"this routine already holds {store.MAX_LOCAL} local reminders, the cap — "
                "delete one that its tally shows is not earning its turns before adding another")
    # The store this reminder joins as (id, pattern) pairs — for global, EVERY library record,
    # so a new id cannot collide with a `listed` row this routine does not hold.
    joined = ([(rec["id"], rec["regex"]) for rec in curated.records(ctx.server.reminders_home)]
              if scope == "global" else [(r.id, r.regex) for r in local])
    kind = store.read_kind(op.get("kind"))
    # Duplicates are per (pattern, KIND) within the SAME store: a local shadowing a global is
    # designed precedence, and promotion needs that overlap for one turn.
    if any(r.regex == op.get("regex") and r.kind == kind and r.scope == scope for r in live):
        return (f"a {scope} {kind} reminder with that exact pattern is already live — revise it "
                "instead of adding a second one that would fire on the same moments")
    taken = {r.id for r in live} | {i for i, _ in joined}
    rid = store.new_id(ctx.run_ts, store.reserved_ids(ctx.routine.dir, taken))
    reminder = Reminder(id=rid, regex=str(op["regex"]), description=str(op["description"]),
                        scope=scope, created_run=ctx.run_id, stats=store.blank_stats(),
                        reach=str(op.get("reach") or "") if scope == "global" else "",
                        kind=kind)
    if scope == "global" and (gate := _approve_global(loop, "add", reminder, op, poll_s)):
        return gate
    loop.reminders.live.append(reminder)     # not `live`: an approval may have re-read the set
    write.persist(loop, reminder, f"add reminder {rid}")
    effect = ("holds a matching action" if reminder.holds
              else f"fires on a matching {kind}")
    return (f"added {rid} ({scope}, {kind}) — /{reminder.regex}/ {effect} from your next "
            "turn on")


def _approve_global(loop: EngineLoop, verb: str, target: Reminder, op: dict, poll_s: float) -> str:
    """The blast-radius gate: a global reminder taxes every capable routine, so the user approves
    the write unless the dial says otherwise (an `add` and a revise/delete are dialled apart).
    Returns "" when the write may proceed, else the note why not — an ASK-BACK returns the
    operator's words and asks for the same op again.
    """
    ctx = loop.ctx
    if ctx.depth > 0:
        return (f"sub-workflows cannot {verb} a GLOBAL reminder — it binds every routine, so it "
                "is a top-level decision; name it in your summary instead")
    grants = ctx.grants
    if grants is not None and not grants.needs_remind_confirm(creating=verb == "add"):
        return ""
    regex = str(op.get("regex") or target.regex)
    description = str(op.get("description") or target.description)
    reach = str(op.get("reach") or target.reach)
    whom = ("every routine whose action matches" if reach == "universal"
            else "every routine whose settings list it")
    ask = handle_ask(loop, {
        "question": f"Approve {verb} of the GLOBAL consequence reminder '{target.id}'? It holds "
                    f"a matching action in {whom} ({reach}).\npattern: {regex}\n"
                    f"caution: {description}",
        "mode": "blocking", "options": ["approve", "decline"],
        "default": "the global reminder store is NOT changed"}, poll_s,
        qtype="reminder-approval", subject=target.id)
    if ask.get("dialog"):
        # a finish carrying the op must not END over the operator's question
        # (`finish/gate.check_finish`)
        loop.reminders.asked_back = True
        return f"{verb} of global reminder {target.id}: " + dialog_reply(
            still_pending(ask), "approval", "carry the same `remind` op again (as it was, or "
            "revised in light of their message), your answer in the `say` of the action it "
            "rides", "The curated store is unchanged until they approve.")
    if not ask.get("answered"):
        return (f"the approval for {verb} of global reminder {target.id} is still open — "
                "the store is unchanged; carry on and revisit it once it is settled")
    if not is_approval(ask["answer"]):
        return f"the user declined the {verb} of global reminder {target.id}"
    return ""
