"""CONTROLLING a run in flight — inject, converse, pause, switch, rewind, cancel a call, abort.

Split out of `api_runs.py` (F393): reading a run and steering one are different jobs, and only
these routes write.

They share one discipline worth stating once: the WEB layer records an intent and the ENGINE
acts on it. A model or deliberation switch, or a newly bound rule, goes into the run's
`control.json` and is applied at the next turn boundary — never written into the run's state
from out here, because the engine is the single writer of everything under `runs/`.

`cancel-action` is the one intent read MID-turn, and for a reason the others do not have: the
engine is blocked inside the running call, so a boundary-applied cancel would arrive only after
the thing it was meant to stop had ended. It is still only recorded here; the engine polls it
(`engine.control.cancelled_for_turn`, inside `utils_run.run_jailed`'s existing abort poll).
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel

from rsched.config import DELIBERATION_LEVELS, EFFORT_LEVELS, load_routine
from rsched.core import pidident
from rsched.core.ids import now_iso
from rsched.core.paths import read_json
from rsched.daemon import active_map
from rsched.daemon.runner_state import abort_process
from rsched.runs import abortmark
from rsched.runs.registry import TERMINAL_STATES
from rsched.web.routines.routines_common import merge_control

from .api_runs import _run_dir, require_active, require_terminal, run_state

router = APIRouter(tags=["run-control"])


async def _file_inbox_message(run_dir: Path, text: str,
                              files: list[UploadFile] | None, via: str) -> None:
    """Deliver a run-page message. Uploads are stored under `attachments/` BESIDE the
    polled inbox — the routine dir, i.e. the run's working dir, so the recorded rels
    resolve for read_file / view_image. The message carries the conversation-style
    attachment block plus the `attachments` rels the engine auto-attaches
    (messages/inbox.py → engine/loop/control.py).
    """
    from rsched.messages import inbox
    from rsched.runs.conversations import attachment_note
    from rsched.web.conversations.conversations_common import _save_attachments

    routine_dir = run_dir.parent.parent
    rels = await _save_attachments(routine_dir, files or [])
    inbox.file_message(routine_dir, text.rstrip() + attachment_note(rels), via=via,
                       extra={"attachments": rels} if rels else None)

@router.post("/runs/{run_id}/inject")
async def inject(request: Request, run_id: str, text: Annotated[str, Form()],
                 files: Annotated[list[UploadFile] | None, File()] = None) -> dict:
    """Queue a user message for the run — multipart, so file attachments ride along
    exactly like a conversation message (saved beside the polled inbox and auto-attached
    by the engine when the main model can show them).
    """
    _, run_dir = _run_dir(request, run_id)
    text = text.replace("\r\n", "\n")   # multipart encodes newlines CRLF; \n is canonical
    if not text.strip():
        raise HTTPException(400, "empty message")
    state = run_state(run_dir)
    await _file_inbox_message(run_dir, text, files, via="web")
    return {"ok": True,
            "delivery": "mid-run" if state not in TERMINAL_STATES else "next-run"}

@router.post("/runs/{run_id}/converse")
async def converse(request: Request, run_id: str, text: Annotated[str, Form()],
                   recipe_edit: Annotated[bool, Form()] = False,
                   files: Annotated[list[UploadFile] | None, File()] = None) -> dict:
    """Append a message (with optional file attachments) to THIS run's conversation.
    Active run: an ordinary injection, picked up at the next turn boundary. Terminal run:
    the message lands in the inbox and the run is resumed in place (rehydrated transcript,
    fresh budget window) — so any run, live or finished, is an open-ended conversation.
    `recipe_edit` is the "editable recipe" checkbox: resume the finished run as a NORMAL
    conversation whose leg may edit this routine's own recipe via the run-scoped marker.
    """
    slug, run_dir = _run_dir(request, run_id)
    text = text.replace("\r\n", "\n")   # multipart encodes newlines CRLF; \n is canonical
    if not text.strip():
        raise HTTPException(400, "empty message")
    routine_dir = run_dir.parent.parent
    if recipe_edit:
        # Validate BEFORE the message is filed, so a rejected unlock delivers nothing.
        from rsched.core.paths import within
        if not within(request.app.state.server.routines_home, routine_dir):
            raise HTTPException(400, "recipe editing applies to routine runs only")
        if run_state(run_dir) not in TERMINAL_STATES:
            raise HTTPException(409, "recipe editing unlocks when a FINISHED run is "
                                     "resumed — wait for the run to finish")
    state = run_state(run_dir)
    # R81: a message to a TERMINAL run resumes it, but resume() refuses while the daemon is
    # draining for a self-update restart — and nothing re-drives a terminal conversation's
    # pending inbox after relaunch (recover_orphans only closes dead-pid ACTIVE runs). Filing
    # first and letting the resume fail strands the message AND returns a 409 that reads as
    # total failure, so the operator blind-resends (each resend a duplicate — the observed
    # 6× spam). Refuse up front, BEFORE filing, with a clear "not saved — resend once" signal.
    # A live (mid-run) message is unaffected: the in-flight run drains it at its next turn
    # boundary; draining does not kill an already-running run.
    if state in TERMINAL_STATES and getattr(request.app.state.runner, "draining", False):
        raise HTTPException(
            503, "the server is restarting — your message was NOT saved. Resend it once, in a "
                 "moment, after the server is back (repeated resends only pile up duplicates).")
    await _file_inbox_message(run_dir, text, files, via="web-converse")
    if state not in TERMINAL_STATES:
        return {"ok": True, "delivery": "mid-run"}
    cfg, _ = load_routine(routine_dir)
    if cfg is None:
        raise HTTPException(404, f"routine {slug!r} not found")
    from rsched.permissions.admin import (
        ADMIN_HEADER,
        admin_token_valid,
        clear_admin_marker,
        write_admin_marker,
    )
    from rsched.runs.revise import clear_revise_marker, write_revise_marker

    if recipe_edit:
        # The "editable recipe" checkbox: the SAME conversation continues, with the sole
        # difference that this leg may edit the routine's own recipe files (one-shot
        # marker, runs/revise.py — cleared when the loop reads it at init).
        write_revise_marker(run_dir, text.strip())
    # D62: an ADMIN resume — the operator drives this conversation leg with the full toolset.
    # The admin token is compared HERE (constant-time, fail-closed) and NEVER reaches the
    # engine; on a match a one-shot marker unlocks capability gating for the resumed leg only.
    admin = admin_token_valid(request.headers.get(ADMIN_HEADER))
    if admin:
        write_admin_marker(run_dir)
    runner = request.app.state.runner
    rid = await runner.resume_terminal(cfg, run_dir.name, reason="converse")
    if not rid:
        # Both markers unlock the NEXT leg of this run dir, whatever starts it. Left behind
        # by a resume that did not happen, they handed a later leg — a plain converse, the
        # run page's resume — the full toolset or recipe editing it never presented for.
        if admin:
            clear_admin_marker(run_dir)
        if recipe_edit:
            clear_revise_marker(run_dir)
        why = runner.resume_blocker(cfg, run_dir.name) or "the run is no longer finished"
        raise HTTPException(409, f"could not resume: {why}")
    return {"ok": True, "delivery": "resumed", "run_id": rid}

@router.post("/runs/{run_id}/pause")
def pause(request: Request, run_id: str) -> dict:
    return _set_pause(request, run_id, True)

@router.post("/runs/{run_id}/resume")
def resume(request: Request, run_id: str) -> dict:
    return _set_pause(request, run_id, False)

def _set_pause(request: Request, run_id: str, value: bool) -> dict:
    _, run_dir = _run_dir(request, run_id)
    state = run_state(run_dir)
    if state in TERMINAL_STATES:
        raise HTTPException(409, f"run is already {state}")
    merge_control(run_dir, {"pause": value, "ts": now_iso()})
    return {"ok": True, "pause": value}

class ModelSwitch(BaseModel):
    model: str = ""      # a catalog model name — blank leaves the role's model as it is
    effort: str = ""     # a reasoning level — blank leaves the role's effort as it is
    kind: str = "main"   # main | tool_call | uncensored (the takeover role)

@router.post("/runs/{run_id}/model")
def switch_model(request: Request, run_id: str, body: ModelSwitch) -> dict:
    """Switch a run's model mid-flight, or on a TERMINAL run so its RESUME starts on the new one
    (F837). control.json is web-owned; the engine applies it at its next turn boundary.
    """
    _, run_dir = _run_dir(request, run_id)
    server = request.app.state.server
    if not (body.model or body.effort):
        raise HTTPException(400, "name a model, an effort, or both")
    if body.model and body.model not in server.models:
        raise HTTPException(400, f"unknown model {body.model!r} — add it to the catalog first")
    if body.effort and body.effort not in EFFORT_LEVELS:
        raise HTTPException(400, f"unknown effort {body.effort!r} (one of {EFFORT_LEVELS})")
    if body.kind not in ("main", "tool_call", "uncensored"):
        raise HTTPException(400, "kind must be main|tool_call|uncensored")
    armed = run_state(run_dir) in TERMINAL_STATES   # F837: no require_active; armed for resume
    # merge per-role into any PENDING switch (two quick per-role POSTs must not race:
    # the dict is replaced wholesale, so without the fold the second would drop the
    # first before the engine drains it at the turn boundary; re-applying an already
    # -set role there is an idempotent assignment, so the refreshed ts is harmless)
    ctrl = read_json(run_dir / "control.json")
    pending = ctrl.get("switch_model") if isinstance(ctrl, dict) else None
    sw = dict(pending) if isinstance(pending, dict) else {}
    if body.model:
        sw[body.kind] = body.model
    if body.effort:
        sw[f"{body.kind}_effort"] = body.effort
    sw["ts"] = now_iso()
    merge_control(run_dir, {"switch_model": sw})
    said = [f"{body.kind} → {body.model}"] * bool(body.model)
    said += [f"{body.kind} effort → {body.effort}"] * bool(body.effort)
    return {"ok": True, "switch": "; ".join(said), "armed_for_resume": armed,
            "when": "at this run's resume" if armed else "at the next turn"}

class DeliberationSwitch(BaseModel):
    level: str   # one of DELIBERATION_LEVELS

@router.post("/runs/{run_id}/deliberation")
def switch_deliberation(request: Request, run_id: str, body: DeliberationSwitch) -> dict:
    """Re-level a live run's deliberation mid-flight (run-scoped, like a model switch: the
    durable value stays in routine.yaml). Writes control.json; the engine applies it at the
    next turn boundary with an engine note carrying the new say contract.
    """
    _, run_dir = _run_dir(request, run_id)
    if body.level not in DELIBERATION_LEVELS:
        raise HTTPException(400, f"unknown level {body.level!r} "
                                 f"(expected one of {DELIBERATION_LEVELS})")
    require_active(run_dir, "switch")
    merge_control(run_dir, {"set_deliberation": {"level": body.level, "ts": now_iso()}})
    return {"ok": True, "switch": f"deliberation → {body.level}"}

@router.post("/runs/{run_id}/supervise")
def supervise_now(request: Request, run_id: str) -> dict:
    """Ask a LIVE run for a supervisory rung — the door F750 opens.

    A person could not start a supervisory run by hand while the run it would supervise was
    live: `runner.fire_blocker` refuses a second run of a routine, and that refusal is right
    (one run per (home, slug): two concurrent runs of one routine would race its
    state). This is not an exemption from it. The ladder already supervises a live run the only
    way that is safe — in-process, at the worker's next turn boundary, as an OVERSIGHT child
    whose turns are its own — so what a person needs is a request ON the run, which is what
    this records (`engine.switches.person_asked` reads it, `engine.ladder.at_boundary` acts).

    It does NOT require `ladder.enabled`: the knob is off on every routine by default, so
    requiring it would shut the door on exactly the run he is watching. The ask is the
    authorization. One ask is one rung — the engine consumes it by reading it.
    """
    _, run_dir = _run_dir(request, run_id)
    require_active(run_dir, "supervise")
    merge_control(run_dir, {"supervise_now": {"ts": now_iso()}})
    return {"ok": True, "supervise": "a rung runs at this run's next turn boundary"}


class ActionCancel(BaseModel):
    turn: int   # the turn whose util/script/shell call is to be stopped

@router.post("/runs/{run_id}/cancel-action")
def cancel_action(request: Request, run_id: str, body: ActionCancel) -> dict:
    """Stop the util, script or shell command RUNNING RIGHT NOW, without ending the run (F586,
    decided as D160-C). Writes control.json; the call itself is polled out of it by
    `engine.control.cancelled_for_turn` inside `utils_run.run_jailed`'s existing wait, so the
    cancel is read mid-turn rather than at a boundary the blocked engine has not reached.

    THE TURN IS REQUIRED, and it is the whole correctness of this endpoint. A bare "cancel the
    current call" flag is read by whichever call is in flight when the engine next looks — for a
    cancel clicked as a long call finishes, that is the NEXT call, which nobody asked to stop.
    The UI's red × renders on one action's row and therefore knows its turn, so the intent
    travels as "stop the call of turn N" and expires by itself when the run moves on.

    Nothing is cleared afterwards: a stale `cancel_action` names a turn that will never run
    again. A finished run is a 409, like the pause — there is no call left to stop.
    """
    _, run_dir = _run_dir(request, run_id)
    if body.turn < 1:
        raise HTTPException(400, "turn must be the 1-based turn whose call to cancel")
    require_active(run_dir, "cancel")
    merge_control(run_dir, {"cancel_action": body.turn, "ts": now_iso()})
    return {"ok": True, "cancel_action": body.turn}

@router.post("/runs/{run_id}/resume-run")
async def resume_run(request: Request, run_id: str) -> dict:
    """Resume an interrupted run in place: re-spawn the engine on the SAME run dir, rehydrating its
    transcript so it continues where it left off (fresh budget window). Only terminal runs.
    """
    slug, run_dir = _run_dir(request, run_id)
    require_terminal(run_dir, "resumes")
    cfg, _ = load_routine(run_dir.parent.parent)
    if cfg is None:
        raise HTTPException(404, f"routine {slug!r} not found")
    runner = request.app.state.runner
    rid = await runner.resume(cfg, run_dir.name, reason="user")
    if not rid:
        # Name the ACTUAL blocker (runner.resume_blocker is what resume itself consults), not
        # the old catch-all list of three — which was shown for a run that was none of them.
        why = runner.resume_blocker(cfg, run_dir.name) or "the run could not be started"
        raise HTTPException(409, f"could not resume: {why}")
    return {"ok": True, "run_id": rid}

class Rewind(BaseModel):
    turn: int   # keep the transcript THROUGH this turn, drop everything after, then resume

@router.post("/runs/{run_id}/rewind")
async def rewind_run(request: Request, run_id: str, body: Rewind) -> dict:
    """D69: rewind a terminal conversation to a chosen turn and re-open it live from there —
    the remedy for a run that died or derailed (e.g. a context overflow) instead of losing it.
    Truncates the transcript through `turn` (archiving the dropped tail) and then resumes on the
    same run dir, so the replay continues from the kept point with a fresh budget window.
    """
    slug, run_dir = _run_dir(request, run_id)
    require_terminal(run_dir, "rewinds")
    from rsched.runs.rewind import rewind_transcript

    info = rewind_transcript(run_dir, body.turn)
    if info is None:
        raise HTTPException(400,
                            f"cannot rewind to turn {body.turn} — no such turn, or it is already "
                            "the last turn (nothing to drop)")
    cfg, _ = load_routine(run_dir.parent.parent)
    if cfg is None:
        raise HTTPException(404, f"routine {slug!r} not found")
    rid = await request.app.state.runner.resume(cfg, run_dir.name, reason="user")
    if not rid:
        raise HTTPException(409, "rewound, but could not resume (already running or draining)")
    return {"ok": True, "run_id": rid, **info}

async def abort_with_fallback(runner, run_id: str, run_dir: Path,
                              reason: str = "cancelled from the console") -> bool:
    """Abort via the runner (daemon-owned runs) with a recorded-pid fallback for runs the
    daemon doesn't track (a CLI run, a pre-restart orphan) — the ONE abort sequence the
    run, conversation, and background endpoints all share.

    It is also where the ABORT BREADCRUMB is written (F751), for the same reason it is the one
    sequence: a signal carries no sender, so the actor has to say who it is BEFORE signalling —
    after the SIGTERM there is no later moment, and the engine's own close-out used to attribute
    every abort to "the user/daemon", which is nobody. `reason` is the DOOR: each caller names
    itself (the run page's abort, a conversation's stop, a background task's cancel), because
    "the user" is the actor for all of them and what differs is what he clicked.

    Only a run its own status still calls ACTIVE is aborted, by either path. A finished run's
    status.json keeps the last pid it had and the kernel may hand that number to anything, so
    the fallback used to SIGTERM whatever GROUP held it now (deleting a conversation with an old
    background task did exactly that); the start time recorded beside the pid refuses that
    (D257, rsched/core/pidident.py). The runner half aborts BY RUN ID in the home this run dir sits
    in (D247): by slug it stopped whichever other run of that routine was live at the time.
    """
    if run_state(run_dir) in TERMINAL_STATES:
        return False
    st = read_json(run_dir / "status.json")
    pid = st.get("pid") if isinstance(st, dict) else None
    # The engine writes its OWN pid into status.json, so this stamps the mark for exactly the
    # process about to be signalled — a mark a later leg finds names another pid and is ignored.
    abortmark.write(run_dir, actor="user", reason=reason, pid=pid)
    if await runner.abort(run_id, active_map.home_of(runner.server, run_dir.parent.parent)):
        return True
    return await abort_process(pid, pidident.recorded_start(st if isinstance(st, dict) else None))

@router.post("/runs/{run_id}/abort")
async def abort(request: Request, run_id: str) -> dict:
    _, run_dir = _run_dir(request, run_id)
    if not await abort_with_fallback(request.app.state.runner, run_id, run_dir,
                                     "aborted from the run page"):
        raise HTTPException(409, "no live process for this run")
    return {"ok": True}
