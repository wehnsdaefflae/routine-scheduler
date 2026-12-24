"""The pre-execution HOLD seam — one interruption per action, whatever asked for it.

Three sources can stop an action before it runs: a CONSEQUENCE REMINDER
(`engine/reminders/remind.py`), a RULE ASSIST (`engine/assists/assist.py`) and outside content's
PROVENANCE (`engine/reminders/provenance.py`, the first outbound action after a util brought outside
content in). This is the one place any of them reaches the turn loop, because:

**The ledger key carries the SOURCE.** Re-emitting a held action IS the confirmation to
proceed; keyed on the bare string, one layer would spend the other's one allowed hold. A
REMINDER holds every action its condition matches (F1026's answer): its key is (reminder id,
action string), and the action's EXECUTION re-arms it, so a reworded action, or the same one
later, meets the caution again. The RULE layer holds once per action string; PROVENANCE once
per scope.

**One interruption per action.** However many sources match, the model is stopped once — the
anti-livelock reasoning applies to all of them. Precedence is specific-before-general: a
reminder (what THIS routine learned), a rule (a standing principle), then provenance.

"Already held" means within the GUARD SCOPE (engine/loop/guardscope.py). A resumed leg rebuilds the
ledger from the hold observations its transcript recorded: the kind names the source,
`reminders` and `action` the (id, string) pairs a reminder hold spent, `action` the string a
rule hold spent, `key` the provenance hold's one key; an action that RAN after it re-arms its
reminders, as it did live.

**An elision re-arms every reminder.** A reminder's hold is spent on the premise that its
caution stays in context; the compaction that drops the conversation's middle drops the caution
too (F1026), so the next matching action meets it again. A rule hold is keyed on its action
string and stays spent. The live loop and the rebuild read the same compaction predicate.
"""

from __future__ import annotations

from rsched.engine.actions import writeform
from rsched.engine.actions.actionschema import canon

#: Every observation kind that means "the action did not run", with the SOURCE whose ledger
#: entry it records. `is_hold` and the ledger's rebuild read this one table, so a third hold
#: kind is a row here.
HOLD_SOURCES = {"reminder_hold": "reminder", "assist_hold": "rule",
                "provenance_hold": "provenance"}
HOLD_KINDS = frozenset(HOLD_SOURCES)


def configure(loop) -> None:
    """This seam's run state: which (source, key) pairs have already held — the key is
    `reminder_key` for the reminder layer, the canonical action string for the rule layer.
    """
    loop.holds = set()


def reminder_key(rid: str, rendered: str) -> str:
    """The reminder layer's ledger key: one reminder on one canonical action string."""
    return f"{rid}\x1f{rendered}"


def rearm(loop, action: dict) -> None:
    """An action that RAN spends no reminder: drop every reminder key on its canonical string
    (and on a riding script's), so the next action the condition matches is held again.
    """
    from rsched.engine.actions import thenscript

    holds = getattr(loop, "holds", None)
    if not holds:
        return
    script = thenscript.riding(action)
    tails = {"\x1f" + canon(part) for part in (action, script) if part is not None}
    loop.holds = {(source, key) for source, key in holds
                  if source != "reminder" or not any(key.endswith(t) for t in tails)}


def rebuild(loop, events: list[dict]) -> None:
    """Re-seed the ledger from the holds recorded inside the guard scope (engine/loop/guardscope.py)
    — a resumed leg's counterpart of `configure`. A hold needs no extra record: its observation
    is the hold, and it already names what it spent (`hold_keys`).
    """
    loop.holds = set()
    action: dict | None = None
    for ev in events:
        payload = ev.get("payload") or {}
        if ev.get("type") == "assistant_action":
            # with its MARKS restored (D342): `rearm` renders this action again, and a resumed
            # leg that rendered it differently would leave the live leg's key uncleared
            action = writeform.restored(ev)
        elif ev.get("type") == "observation" and is_hold(payload):
            source = HOLD_SOURCES[payload["kind"]]
            loop.holds.update((source, key) for key in hold_keys(payload))
        elif ev.get("type") == "observation" and action is not None:
            rearm(loop, action)
        elif ev.get("type") == "compaction":
            after_compaction(loop, payload)


def after_compaction(loop, payload: dict) -> None:
    """Re-arm every spent REMINDER hold when a compaction ELIDED the middle of the context —
    the caution each was traded for went with it. A background archival landing, a clamp or a
    window correction elides nothing new and re-arms nothing.
    """
    holds = getattr(loop, "holds", None)   # a loop that never configured the seam holds nothing
    if holds and payload.get("elided_messages") and not payload.get("background"):
        loop.holds = {(source, key) for source, key in holds if source != "reminder"}


def hold_keys(obs: dict) -> list[str]:
    """What one recorded hold spent in its source's ledger: the reminder ids it listed, or the
    action string a rule hold stopped.
    """
    if obs.get("kind") == "reminder_hold":
        return [reminder_key(str(r.get("id") or ""), str(obs.get("action") or ""))
                for r in obs.get("reminders") or []]
    if obs.get("kind") == "provenance_hold":
        return [str(obs.get("key") or "")]     # once per scope, whatever the action
    return [str(obs.get("action") or "")]


def is_hold(obs: dict) -> bool:
    """Did this observation report a HELD action — one the engine did not execute?

    The predicate behind two consequences that must stay in step: a held action grounds no
    finish (`executed_actions`, live and rebuilt on resume) and spends no allow-once grant
    (spent by USE, not by attempt).
    """
    return bool(obs) and obs.get("kind") in HOLD_KINDS


def held_before(loop, source: str, key: str) -> bool:
    """Has THIS source already held on THIS key (`reminder_key`, a rule hold's action string)
    in this guard scope — this run, or this reply of a conversation?
    """
    return (source, key) in loop.holds


def mark_held(loop, source: str, key: str) -> None:
    loop.holds.add((source, key))


def before_dispatch(loop, action: dict) -> dict | None:
    """Ask each source, in precedence order, for a reason to hold this action.

    Returns the observation the model reads INSTEAD of the action's result, or None to let it
    execute. The canonical string is computed once here and handed to every source, so the two
    layers can never disagree about what the action was.

    A write carrying a script (`then_script`, engine/actions/thenscript.py) is asked about TWICE: as
    itself, then as the script alone. A held script holds the whole action, and the
    observation names what it rode on.
    """
    from rsched.engine.actions import thenscript
    from rsched.engine.assists import assist
    from rsched.engine.reminders import provenance, remind

    script = thenscript.riding(action)
    for part in (action, script) if script is not None else (action,):
        rendered = canon(part)
        for source in (remind, assist, provenance):
            obs = source.hold(loop, part, rendered)
            if obs is not None:
                loop.ctx.holds += 1      # a quality signal (engine/finish/runrecord.py)
                return obs if part is action else {**obs, "rides": canon(action)}
    return None


def after_dispatch(loop, action: dict, obs: dict) -> bool:
    """What an action that went through the seam leaves behind, and whether it was HELD: the
    provenance source notes outside content entering the run on the observation itself, which
    is how a resumed leg finds it again (engine/reminders/provenance.py); an action that ran re-arms
    its reminders (`rearm`).
    """
    from rsched.engine.reminders import provenance

    provenance.observe(loop, action, obs)
    held = is_hold(obs)
    if not held:
        rearm(loop, action)
    return held
