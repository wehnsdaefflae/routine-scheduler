"""The consequence-reminder layer: which reminders FIRE, and what the model reads when one does.

A reminder is a caution the model left itself about an action's unintended effect. Before an
action executes, its canonical string is tested against the live set and a match HOLDS the
action, because a caution arriving with the observation arrives after the consequence. Every
other trigger kind describes what already happened, so its fire rides the turn's observation and
costs no turn. Each fire counts once in the reminder's tally and owes one label (`ops.py`).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from rsched.engine.assists import dispatch, points
from rsched.engine.loop import hold as hold_seam
from rsched.engine.observations.outcome import is_failure
from rsched.engine.observations.render import format_observation
from rsched.hooks.model import HOLDING_KINDS
from rsched.reminders import liveset, store
from rsched.reminders.store import LABEL_HELP, Reminder

if TYPE_CHECKING:
    from rsched.engine.loop.loop import EngineLoop

#: This layer's name in the shared hold ledger (`engine/loop/hold.py`).
SOURCE = "reminder"
#: How many turns the model has to volunteer a label before it is asked once: a `did`/`didnt`
#: is only known a turn AFTER the action ran.
NUDGE_AFTER = 2


@dataclass
class ReminderState:
    """What ONE run holds about its reminders, kept as `loop.reminders`."""

    #: The live set, read once and kept in step with this run's own ops.
    live: list[Reminder] = field(default_factory=list)
    #: The capability level the set was read at — what `refresh` compares against.
    level: str = "none"
    #: `ctx.user_replies` as of the last turn, so `turn:answer` fires on a reply's ARRIVAL.
    replies_seen: int = 0
    #: id -> fires not labelled yet; a label answers one fire, once.
    owed: dict[str, int] = field(default_factory=dict)
    #: The last fire's reminders still waiting for a label, and the turns until the nudge.
    unlabelled: list[str] = field(default_factory=list)
    nudge_in: int = 0
    #: Side-field payloads a re-driven finish already applied (`fields.replay_key`).
    replayed: set[str] = field(default_factory=set)
    #: This turn's op came back as an ask-back, so the finish carrying it may not stand.
    asked_back: bool = False

    def update(self, target: Reminder, **changes: Any) -> Reminder:
        """`target` with `changes`, in its place in the live set when it is there."""
        updated = replace(target, **changes)
        self.live = [updated if r.id == target.id else r for r in self.live]
        return updated

    def drop(self, rid: str) -> None:
        """Take one reminder out of the live set; the store is the caller's."""
        self.live = [r for r in self.live if r.id != rid]

    def owe_label(self, rid: str) -> None:
        self.owed[rid] = self.owed.get(rid, 0) + 1

    def settle_label(self, rid: str) -> bool:
        """Spend one owed label; False when no fire of `rid` is waiting for one."""
        if self.owed.get(rid, 0) < 1:
            return False
        self.owed[rid] -= 1
        return True


def configure(loop: EngineLoop) -> None:
    """This layer's run state, built once at loop construction."""
    loop.reminders = ReminderState(live=_load(loop), level=_level(loop),
                                   replies_seen=loop.ctx.user_replies)


def _level(loop: EngineLoop) -> str:
    """The capability level in force — "none" for an ungated direct construction."""
    grants = loop.ctx.grants
    return grants.reminders if grants is not None else "none"


def _load(loop: EngineLoop) -> list[Reminder]:
    """The live set off disk. Read ONCE per level, not per turn: the composed prompt is an
    append-only caching contract. An unreadable store is an empty set, never a failed run.
    """
    ctx = loop.ctx
    try:
        return liveset.active(ctx.routine.dir, ctx.server.reminders_home, _level(loop),
                              list(getattr(ctx.routine, "shared_reminders", None) or []),
                              ctx.run_id, routines_home=ctx.server.routines_home)
    except OSError:
        return []


def refresh(loop: EngineLoop) -> None:
    """Re-read the set when the capability LEVEL has moved since it was read.

    At level `none` the store is not read, so a grant landing mid-run would leave the set empty
    — and a definition write rebuilt from it would drop every earlier row. A re-read can only
    ADD: what this run applied is on disk by the time any op returns.
    """
    if (level := _level(loop)) != loop.reminders.level:
        loop.reminders.live = _load(loop)
        loop.reminders.level = level


# ── which reminders fire ──────────────────────────────────────────────────────────────────

def payload_of(kind: str) -> str:
    """The payload (`points.PAYLOADS`) a reminder of this trigger kind delivers at its point:
    `hold` for a kind that can stop an action, else `remind`.
    """
    return "hold" if str(kind or "") in HOLDING_KINDS else "remind"


def matching_at(loop: EngineLoop, kind: str, target: str) -> list[Reminder]:
    """The live reminders of `kind` that FIRE on `target` — the text the kind is matched
    against — in the set's order.

    Decided by the hook-point registry, so a pattern that raises means "did not fire" and a
    kind mapped to no point fires nothing: a direct-match fallback would make the registry
    advisory.
    """
    point = points.for_trigger(kind)
    if not point:
        return []
    return dispatch.at(point, [r for r in loop.reminders.live if r.kind == kind],
                       lambda r: r.matches(target), payload=lambda r: payload_of(r.kind))


def _count_fires(loop: EngineLoop, hits: list[Reminder]) -> list[Reminder]:
    """Record a fire on every reminder that just matched, arm the label each is owed, and return
    them with their new tallies. Every fire point comes here, so `fires` is one denominator.
    """
    state = loop.reminders
    counted = [state.update(hit, stats=store.record(loop.ctx.routine.dir, hit, "fires"))
               for hit in hits]
    for hit in counted:
        state.owe_label(hit.id)
    state.unlabelled = [hit.id for hit in counted]
    state.nudge_in = NUDGE_AFTER
    return counted


def hold(loop: EngineLoop, action: dict, rendered: str) -> dict | None:  # noqa: ARG001 — the seam calls every source with ONE signature; this layer matches on the rendering alone
    """This layer's answer for the shared pre-execution seam (`engine/loop/hold.py`): the
    observation the model reads instead of the action's result, or None to let it execute.

    `rendered` is the canonical action string. A reminder holds unless it held THIS string and
    the action has not run since: re-emitting a held action is the confirmation.
    """
    hits = [h for h in matching_at(loop, "action", rendered)
            if not hold_seam.held_before(loop, SOURCE, hold_seam.reminder_key(h.id, rendered))]
    if not hits:
        return None
    for hit in hits:
        hold_seam.mark_held(loop, SOURCE, hold_seam.reminder_key(hit.id, rendered))
    # the tally rides the observation: `observations.holds` shows it for a pattern that looks too broad
    return {"kind": "reminder_hold", "action": rendered,
            "reminders": [{"id": h.id, "scope": h.scope, "description": h.description,
                           "owner": h.owner, "stats": dict(h.stats)}
                          for h in _count_fires(loop, hits)]}


# ── the fires that ride an observation ────────────────────────────────────────────────────

def at_observation(loop: EngineLoop, action: dict, obs: dict) -> str:
    """The tail this turn's observation gains for the kinds that cannot hold — "" when nothing
    fired.

    Each kind is matched against its own text: `result`, the observation as the model reads it;
    `prose`, the turn's `say`; `turn:<moment>`, the moment's name above the observation, so a
    pattern may anchor on `^turn:error`.
    """
    if not loop.reminders.live:
        return ""
    result = format_observation(obs)
    return _ride(loop, [("result", result), ("prose", str(action.get("say") or "")),
                        *((f"turn:{moment}", f"turn:{moment}\n{result}")
                          for moment in turn_moments(loop, action, obs))])


def at_finish(loop: EngineLoop, action: dict) -> str:
    """The `turn:finish` moment — the tail the finish observation carries, "" when nothing
    fired. A finish produces no ordinary observation, so this is its own fire point.
    """
    return _ride(loop, [("turn:finish", f"turn:finish\n{action.get('summary') or ''!s}")])


def _ride(loop: EngineLoop, targets: Iterable[tuple[str, str]]) -> str:
    """Match every (kind, text) target, count what fired, and word it as an observation tail."""
    fired = [hit for kind, text in targets for hit in matching_at(loop, kind, text)]
    if not fired:
        return ""
    return "\n" + "\n".join(_fired_line(hit) for hit in _count_fires(loop, fired))


def turn_moments(loop: EngineLoop, action: dict, obs: dict) -> list[str]:
    """Which special moments THIS turn is — usually none: the run's `first` turn, a `question`
    asked, an `answer` that arrived with it, an `error` observed. `finish` is `at_finish`'s.
    """
    state, ctx = loop.reminders, loop.ctx
    moments = []
    if ctx.turn <= 1:
        moments.append("first")
    if action.get("kind") == "ask_user":
        moments.append("question")
    if state.replies_seen < ctx.user_replies:
        state.replies_seen = ctx.user_replies
        moments.append("answer")
    if is_failure(obs):
        moments.append("error")
    return moments


def _fired_line(hit: Reminder) -> str:
    """One line, one shape, for every non-holding kind — what fired, on what, and the caution.
    A FOREIGN hook names its owner, so the holder can tell it may dispose of it.
    """
    moment = hit.kind.removeprefix("turn:")
    on = moment if moment == hit.kind else f"{moment} turn"
    whose = f"set by `{hit.owner}`" if hit.foreign else "your own caution"
    tail = (f" ({hit.owner} set this: carry remind_feedback with disposition keep/mute/remove to "
            f"decide its fate, and {LABEL_HELP})" if hit.foreign
            else f" (label it with remind_feedback: {LABEL_HELP})")
    return f"[REMINDER {hit.id} — {whose}, on this turn's {on}] {hit.description}{tail}"
