"""Approving a revision to a recipe, which always hands it to a run of the routine that owns the
recipe.

A proposal is PROSE a run reasoned about a recipe, not a diff, so nothing out here could turn it
into an edit. A revision a run proposed to its OWN recipe resumes that run, whose transcript
holds the reasoning, for one NARROW leg with the recipe unlocked (`runs/revise.py`,
`engine/finish/reviseleg.py`). One proposed for ANOTHER routine's recipe waits for that
routine's next run as an invitation (`messages/recipe_invitations.py`).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from rsched.config import RoutineConfig, ServerConfig, load_routine
from rsched.daemon import active_runs
from rsched.daemon.runner import Runner
from rsched.engine.finish import recipeproposal
from rsched.messages import inbox, recipe_invitations
from rsched.runs import revise
from rsched.runs.registry import TERMINAL_STATES
from rsched.web.routines.lookup import server_of
from rsched.web.runs.lookup import run_state

from .records import standing

router = APIRouter(tags=["pending"])


class Edited(BaseModel):
    """The operator's OWN wording for the revision; absent, the run's lines stand."""

    lines: list[str] = []


@dataclass(frozen=True)
class _ProposingRun:
    """The run a proposal came from. `ts` is "" when the record names none."""

    slug: str
    run_id: str
    ts: str
    routine_dir: Path

    @property
    def dir(self) -> Path:
        return self.routine_dir / "runs" / self.ts


def _proposing_run(server: ServerConfig, rec: dict) -> _ProposingRun:
    slug = str(rec.get("routine") or "")
    run_id = _run_id(rec)
    return _ProposingRun(slug=slug, run_id=run_id, ts=run_id.partition(":")[2],
                         routine_dir=server.routines_home / slug)


def _run_id(rec: dict) -> str:
    return str((rec.get("fields") or {}).get("run_id") or rec.get("run_id") or "")


def _stated(lines: object) -> list[str]:
    """The lines that say something, as given."""
    return [str(x) for x in lines if str(x).strip()] if isinstance(lines, list) else []


# ---- another routine's recipe ----------------------------------------------------------------

def invite_target(server: ServerConfig, rec: dict) -> dict:
    """Hand an approved revision to the routine whose recipe it is about. Raises ValueError when
    it cannot be handed over: no lines, no such routine, or too many already waiting.
    """
    fields = rec.get("fields") or {}
    target = str(fields.get("target") or "")
    lines = _stated(fields.get("lines"))
    if not lines:
        raise ValueError("this proposal names no revision — discard it")
    if not (server.routines_home / target / "routine.yaml").is_file():
        raise ValueError(f"routine {target!r} is gone — discard this proposal")
    entry = recipe_invitations.invite(server.routines_home, target, lines=lines,
                                      by=str(rec.get("routine") or ""), run_id=_run_id(rec),
                                      approved_by=str(rec.get("id") or ""))
    if entry is None:
        raise ValueError(f"{target} already has {recipe_invitations.MAX_PENDING} revisions "
                         "waiting for its next run — approve this once it has run")
    return {"revises": target, "lines": lines, "armed": True}


# ---- the proposing run's own recipe ----------------------------------------------------------

def _refusal(server: ServerConfig, run: _ProposingRun, runner: Runner) -> tuple[str, str]:
    """(the run's state, why approving is refused now) — the refusal is "" exactly when
    `apply_recipe_revision` would accept. The route and the card both read this one predicate,
    so the card never offers a click the server answers with a 409.
    """
    if not run.ts or not run.dir.is_dir():
        return "", (f"the run that proposed this ({run.run_id or 'unknown'}) is no "
                    "longer on disk, so there is no leg to resume — apply the "
                    f"revision from {run.slug}'s own recipe editor and discard this "
                    "proposal")
    state = run_state(run.dir) or ""
    if state not in TERMINAL_STATES:
        return state, (f"{run.run_id} is running again — recipe editing unlocks on a "
                       "FINISHED run; approve this once it ends")
    if runner.is_active(active_runs.home_of(server, run.routine_dir), run.slug):
        # The engine writes its last status before its process winds down, and a resume is
        # refused until that process is gone. The card shows this under "unlocks when the run
        # finishes", so the sentence names the process.
        return state, (f"{run.run_id} is still winding down — recipe editing unlocks once its "
                       "process has ended; approve this in a moment")
    return state, revise.arm_blocker(run.dir)


def with_revise_state(server: ServerConfig, rec: dict, runner: Runner) -> dict:
    """A recipe-revision row plus `run_state` and `revise_blocked` for its card; any other kind
    unchanged. Computed per request: the memoized queue read does not notice a run finishing.
    """
    if rec.get("kind") != recipeproposal.KIND:
        return rec
    state, refusal = _refusal(server, _proposing_run(server, rec), runner)
    return {**rec, "run_state": state, "revise_blocked": refusal}


_APPROVED = ("The operator approved the recipe revision(s) you proposed when you finished. Your "
             "recipe is writable to you on THIS leg only, and this leg exists only to make them:")

_APPROVED_EDITED = (
    "The operator decided a revision to your recipe and EDITED THE WORDING before "
    "approving it — THE LINES BELOW ARE HIS, not the ones you proposed when you "
    "finished. Where they differ from what you wrote, his version is the decision: "
    "implement it as given rather than restoring your own phrasing. Your recipe is "
    "writable to you on THIS leg only, and this leg exists only to make them:")

_HOW = ("Edit main.md / stages/ / tuning.yaml with edit_file (a "
        "narrow anchor, not a rewrite; independent edits may ride one reply), read each "
        "changed file back ONCE, then finish with one line per change. Nothing else: no "
        "orientation (the transcript above is your context), no records (ledger, notes, "
        "memory, state files) and no accounting — the run's work was accounted for when it "
        "finished, its verdict stands, and your summary is appended to its result. If a "
        "line turns out to be wrong on re-reading, say so in the summary and leave that "
        "file alone.")


def _instruction(lines: list[str], *, edited: bool) -> str:
    """What the resumed leg is told. It says WHOSE words the lines are: a leg told that the
    operator's sentence is its own would defend wording it never chose.
    """
    body = "\n".join(f"- {line}" for line in lines)
    return f"{_APPROVED_EDITED if edited else _APPROVED}\n\n{body}\n\n{_HOW}"


def _approved(rec: dict, body: Edited | None, run: _ProposingRun) -> tuple[list[str], bool]:
    """(the lines the leg is to implement, whether they are the operator's own words)."""
    typed = body.lines if body is not None else []
    edited = [line.strip() for line in typed if line.strip()]
    if typed and not edited:
        # An emptied box is no request for the wording he just deleted.
        raise HTTPException(400, "the edited revision is empty — type the change you want, or "
                                 "discard the proposal")
    if edited:
        return edited[:recipeproposal.MAX_LINES], True
    proposed = _stated((rec.get("fields") or {}).get("lines"))
    if not proposed:
        raise HTTPException(400, "this proposal names no revision — discard it")
    if prior := revise.approved_lines(run.dir):
        # The last leg this card armed died before the edit. What it was told may have been the
        # operator's wording, which only the arming record holds.
        return prior[:recipeproposal.MAX_LINES], bool(revise.armed(run.dir).get("edited"))
    return proposed, False


@router.post("/pending-creations/{pid}/revise")
async def apply_recipe_revision(request: Request, pid: str, body: Edited | None = None) -> dict:
    """Approve a run's revision of its own recipe: resume that run with the recipe writable.

    The card stays until the resumed leg authors a finish (`revise.settle` drops it), because a
    leg can die before it edits anything.
    """
    server = server_of(request)
    runner: Runner = request.app.state.runner
    rec = standing(server, pid)
    if rec.get("kind") != recipeproposal.KIND:
        raise HTTPException(400, f"proposal {pid!r} is a {rec.get('kind')!r}, not a recipe "
                                 "revision — approve it on its own card")
    run = _proposing_run(server, rec)
    lines, edited = _approved(rec, body, run)
    if refusal := _refusal(server, run, runner)[1]:
        raise HTTPException(409, refusal)
    cfg, _problems = load_routine(run.routine_dir)
    if cfg is None:
        raise HTTPException(404, f"routine {run.slug!r} is gone — discard this proposal")
    resumed, arms = await _resume_unlocked(runner, cfg, run, pid, lines, edited=edited)
    return {"ok": True, "id": pid, "resumed": resumed, "routine": run.slug, "lines": lines,
            "edited": edited, "arms": arms}


async def _resume_unlocked(runner: Runner, cfg: RoutineConfig, run: _ProposingRun, pid: str,
                           lines: list[str], *, edited: bool) -> tuple[str, int]:
    """Arm the narrow leg and resume the run into it: (the resumed run's id, legs armed so far).

    A resume that is refused (409) or raises takes back all three things written here. A marker left
    behind would unlock the recipe for a later leg nobody approved that for; a message left
    behind would wake the run as an ordinary leg, told to edit a recipe that is sealed to it.
    """
    text = _instruction(lines, edited=edited)
    # First, because it must survive a leg that dies on its first model call.
    arms = revise.arm(run.dir, proposal=pid, lines=lines, edited=edited)
    revise.write_revise_marker(run.dir, text, leg=revise.NARROW)
    # A LIVE via: a resumed leg drains it at boot, where any other would wait for a fresh run.
    message = inbox.file_message(run.routine_dir, text, via="web-converse")
    resumed = None
    try:
        resumed = await runner.resume_terminal(cfg, run.ts, reason="converse")
    finally:
        if not resumed:
            revise.clear_revise_marker(run.dir)
            revise.disarm(run.dir)
            message.unlink(missing_ok=True)
    if resumed:
        return resumed, arms
    why = runner.resume_blocker(cfg, run.ts) or "the run could not be resumed"
    raise HTTPException(409, f"could not resume {run.run_id}: {why}")
