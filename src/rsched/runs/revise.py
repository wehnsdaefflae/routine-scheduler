"""REVISE-RECIPE: the run-scoped unlock that lets one leg of a run edit its OWN recipe, and the
durable record of the approval that armed it.

The MARKER (`revise.json`) is dropped in a finished run's dir before it is resumed; the loop
reads it once and grants that leg alone recipe self-write plus `REVISE_KINDS`, so the recipe
stays sealed to every ordinary run and `routine.yaml` to all. The ARMING RECORD
(`revise-arm.json`) is written before an approved revision's leg resumes and is released only
by a finish the MODEL authored: a leg that dies first leaves the approved lines on disk and
its card actionable, at most `MAX_ARMS` times.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Protocol

from rsched.config import ServerConfig
from rsched.core.ids import now_iso
from rsched.core.paths import atomic_write_json, read_json
from rsched.messages import pending

from .transcript import stream_events

log = logging.getLogger("rsched.runs.revise")

# ---- the unlock marker ---------------------------------------------------------------------

REVISE_MARKER = "revise.json"
#: The file-edit kinds a revise leg gets on top of its normal tools, so it can read and rewrite
#: its recipe even when the routine's workflow `tools:` list omits them.
REVISE_KINDS = ("read_file", "write_file", "edit_file")
#: The marker's `leg` value for a NARROW leg — an approved recipe-revision card, which buys an
#: edit and nothing else. A revise asked for from the run view writes none.
NARROW = "edit"


def write_revise_marker(run_dir: Path, instruction: str, *, leg: str = "") -> None:
    """Drop the marker the loop reads at init — before the run is resumed."""
    atomic_write_json(run_dir / REVISE_MARKER,
                      {"instruction": instruction, **({"leg": leg} if leg else {})})


def revise_marker(run_dir: Path) -> dict | None:
    """The revise request standing for this run (`{instruction, leg?}`), or None."""
    obj = read_json(run_dir / REVISE_MARKER)
    return obj if isinstance(obj, dict) else None


def is_narrow(marker: dict | None) -> bool:
    """Does this marker arm a NARROW leg rather than a full one?"""
    return bool(marker) and (marker or {}).get("leg") == NARROW


def clear_revise_marker(run_dir: Path) -> None:
    """One-shot: the unlock covers exactly the leg that was asked for, nothing after."""
    try:
        (run_dir / REVISE_MARKER).unlink(missing_ok=True)
    except OSError:
        pass


# ---- the arming record ---------------------------------------------------------------------

#: Beside the marker in the proposing run's own dir, so retention prunes the two together.
ARM_RECORD = "revise-arm.json"

#: How many legs one approved card may arm. More than one, because a leg's first failure is a
#: transport fact and not the operator's; bounded, because a card whose leg dies every time must
#: stop being offered. It counts legs that died AT THE WORK: one that never took a turn is
#: refunded (`refund`).
MAX_ARMS = 3


class _Leg(Protocol):
    """What the arming record reads of the engine's run context."""

    @property
    def run_dir(self) -> Path: ...
    @property
    def run_id(self) -> str: ...
    @property
    def server(self) -> ServerConfig: ...
    @property
    def turn(self) -> int: ...
    @property
    def budget_base_turn(self) -> int: ...


def arm_record_path(run_dir: Path) -> Path:
    """Where a run's arming record lives."""
    return run_dir / ARM_RECORD


def armed(run_dir: Path) -> dict:
    """The arming record standing for this run's revise leg, or {} when there is none."""
    rec = read_json(arm_record_path(run_dir))
    return rec if isinstance(rec, dict) else {}


def approved_lines(run_dir: Path) -> list[str]:
    """The wording the last arming told the leg to implement — read back on a RE-ARM, because
    the operator's edit of the card is held nowhere else once the leg given it has died.
    """
    return [str(x) for x in (armed(run_dir).get("lines") or []) if str(x).strip()]


def arms_spent(run_dir: Path) -> int:
    """How many legs this run's approval is charged for."""
    return int(armed(run_dir).get("arms") or 0)


def legs_that_reached_the_work(run_dir: Path) -> int | None:
    """How many revise legs of this run ACTED, read from its transcript — None when there is no
    transcript to read.

    A leg's `finish` event carries `revise_leg`; it reached the work when an `assistant_action`
    stands between that finish and the one before it. The transcript is the record and the
    counter a cache of it: a leg that never reaches its own ending is never refunded there.
    """
    path = Path(run_dir) / "transcript.jsonl"
    if not path.exists() and not path.with_suffix(".jsonl.gz").exists():
        return None
    acted = reached = 0
    for ev in stream_events(path):
        kind = ev.get("type")
        if kind == "assistant_action":
            acted += 1
        elif kind == "finish":
            if (ev.get("payload") or {}).get("revise_leg") and acted:
                reached += 1
            acted = 0
    return reached


def _reconciled(run_dir: Path, spent: int) -> int:
    """The charge the transcript supports, written back once when it is lower than the count.

    Asked only at the cap: streaming a transcript is too dear for an ordinary read. It fails
    CLOSED on anything unreadable, because the cap is a safety rail and no evidence is not
    evidence of innocence.
    """
    reached = legs_that_reached_the_work(run_dir)
    if reached is None or reached >= spent:
        return spent
    rec = armed(run_dir)
    if not rec:
        return spent
    try:
        atomic_write_json(arm_record_path(run_dir), {**rec, "arms": reached})
    except OSError:
        log.warning("could not correct the revise arming count in %s", run_dir)
        return spent
    log.info("revise arming count in %s corrected from %d to %d (its transcript shows %d legs "
             "reaching the work)", run_dir, spent, reached, reached)
    return reached


def arm_blocker(run_dir: Path) -> str:
    """Why this approval may NOT arm another leg, or "" when it may — one sentence for the card
    and the refusing route alike, so no click is spent discovering a refusal.

    At the cap the count is first reconciled against the transcript: that is the one place a
    charge nothing gave back costs the operator an approval.
    """
    spent = arms_spent(run_dir)
    if spent >= MAX_ARMS:
        spent = _reconciled(run_dir, spent)
    if spent >= MAX_ARMS:
        return (f"this approval has already armed {spent} revise legs (cap {MAX_ARMS}) and none "
                "of them finished the edit — something is failing before the leg can work. Make "
                "the change from the routine's own recipe editor and discard this proposal")
    return ""


def arm(run_dir: Path, *, proposal: str, lines: list[str], edited: bool = False) -> int:
    """Record the approval DURABLY, before any resume is asked for; returns the arms now spent.

    `lines` is what the leg is told to implement, `edited` whether those words are the
    operator's rather than the run's, and `proposal` the card the releasing finish consumes.
    """
    spent = arms_spent(run_dir) + 1
    atomic_write_json(arm_record_path(run_dir),
                      {"proposal": proposal, "lines": list(lines), "arms": spent,
                       "edited": bool(edited), "armed_at": now_iso()})
    return spent


def disarm(run_dir: Path) -> None:
    """Give back the attempt of an arming whose resume was REFUSED, dropping the record at zero:
    no leg started, so nothing may stay charged and the card still holds the wording.
    """
    rec = armed(run_dir)
    if not rec:
        return
    spent = arms_spent(run_dir) - 1
    try:
        if spent <= 0:
            arm_record_path(run_dir).unlink(missing_ok=True)
        else:
            atomic_write_json(arm_record_path(run_dir), {**rec, "arms": spent})
    except OSError:
        log.warning("could not give back a refused revise arming in %s", run_dir)


def refund(run_dir: Path) -> int:
    """Give back an attempt a leg was armed for but never spent; returns the arms now spent.

    Unlike `disarm`, the record SURVIVES at zero: a leg that armed has replaced the card's
    lines with the operator's, and this record is then the only place they are held.
    """
    rec = armed(run_dir)
    if not rec:
        return 0
    spent = max(arms_spent(run_dir) - 1, 0)
    try:
        atomic_write_json(arm_record_path(run_dir), {**rec, "arms": spent})
    except OSError:
        log.warning("could not give back an unused revise arming in %s", run_dir)
        return arms_spent(run_dir)
    return spent


def took_no_turn(ctx: _Leg) -> bool:
    """Did this leg end before the model acted even once? The turn budget is re-based at the
    resume point, so the leg's own count is the turns past that base.
    """
    return ctx.turn - ctx.budget_base_turn <= 0


def _standing_note(rec: dict, left: int) -> str:
    """What the leg's own result says about an approval it did not use up."""
    pid = str(rec.get("proposal") or "the proposal")
    if left <= 0:
        return (f"\n[The approved recipe revision was NOT applied: this leg ended without an "
                f"authored finish, and {pid} has now spent its {MAX_ARMS} arming attempts. Its "
                "approved lines are on the record in this run dir; make the change from the "
                "routine's own recipe editor.]")
    return (f"\n[The approved recipe revision was NOT applied: this leg ended without an "
            f"authored finish, so the approval was not consumed. {pid} still stands on the "
            f"Decisions page with the approved lines and can arm another leg "
            f"({left} of {MAX_ARMS} attempts left).]")


def settle(ctx: _Leg, *, authored: bool) -> str:
    """End a narrow revise leg's hold on the approval; returns the line for the leg's result.

    An AUTHORED finish consumes the card, whatever the leg decided to do with the lines. Any
    other ending keeps it and says so, charging nothing for a leg that never took a turn.
    Best-effort: a store write never fails a finished run.
    """
    rec = armed(ctx.run_dir)
    if not rec:
        return ""
    try:
        if authored:
            pending.drop(ctx.server.routines_home, str(rec.get("proposal") or ""))
            arm_record_path(ctx.run_dir).unlink(missing_ok=True)
            return ""
        spent = refund(ctx.run_dir) if took_no_turn(ctx) else arms_spent(ctx.run_dir)
        return _standing_note(rec, MAX_ARMS - spent)
    except OSError:
        log.warning("could not settle the revise arming for %s", ctx.run_id)
        return ""
