"""Run access: index, transcripts (paged + the live WebSocket tail), the per-run read models, and
the one reader of a run's state (`run_state` + the two guards every control route in
api_run_control uses).
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, WebSocket
from starlette.requests import HTTPConnection

from rsched.core.ids import is_slug, parse_run_id
from rsched.core.paths import read_json
from rsched.readmodels import attention as attention_rm
from rsched.readmodels.run_view import ladder as ladder_rm
from rsched.runs import registry
from rsched.runs.registry import TERMINAL_STATES
from rsched.runs.transcript import read_events
from rsched.web.live.streams import serve, traced_run_stream

router = APIRouter(tags=["runs"])
#: The live tail is a WebSocket, so it sits on a router with NO bearer dependency — an HTTP
#: dependency fails on a websocket scope — and is admitted by its stream ticket inside
#: `streams.serve` instead (appwiring mounts it separately, beside the noVNC socket).
ws_router = APIRouter(tags=["runs"])

#: A transcript byte offset. Only ever one the server handed out, so never negative — a
#: negative one reached a text-mode seek and came back a 500.
Offset = Annotated[int, Query(ge=0)]


def _run_dir(request: HTTPConnection, run_id: str) -> tuple[str, Path]:
    """Resolve a run id in any of the three run homes — a conversation's or a detached task's
    run is a run like any other (transcript, live tail, inject, converse, abort all apply). The
    owning routine/conversation dir is always run_dir.parent.parent.
    """
    try:
        slug, ts = parse_run_id(run_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    server = request.app.state.server
    for home in registry.all_homes(server):
        run_dir = home / slug / "runs" / ts
        if run_dir.is_dir():
            return slug, run_dir
    raise HTTPException(404, f"no run {run_id!r}")


@router.get("/runs")
def run_index(request: Request, routine: str | None = None,
              limit: Annotated[int, Query(ge=1)] = 30) -> list[dict]:
    """Recent runs, newest first. `routine` filters to ONE slug, resolved across all three
    homes like _run_dir — a conversation's or a detached task's runs list here too;
    without it, the index covers routines_home (the dashboard's world). The slug is checked
    like a run id's own: it is joined onto each home, and `../` would walk out of them.
    """
    server = request.app.state.server
    if routine and not is_slug(routine):
        raise HTTPException(400, f"not a routine slug: {routine!r}")
    if routine:
        runs = next((registry.run_index(home / routine, routine)
                     for home in registry.all_homes(server)
                     if (home / routine / "routine.yaml").exists()), [])
    else:
        runs = [r for info in registry.scan(server).values() for r in info.runs]
    runs.sort(key=lambda r: r.ts, reverse=True)
    return [{"run_id": r.run_id, "routine": r.run_id.split(":", 1)[0], "ts": r.ts,
             "state": r.state, "turn": r.turn, "summary": r.summary[:200],
             "usage": r.usage, "elapsed_s": r.elapsed_s, "updated": r.updated}
            for r in runs[:limit]]


def run_state(run_dir: Path) -> str | None:
    """The run's state off its status.json, or None for a run with no readable status.

    One reader for every route that guards on it — the `isinstance` dance at each site was
    the reason the three 409 wordings drifted apart.
    """
    st = read_json(run_dir / "status.json")
    return st.get("state") if isinstance(st, dict) else None


def require_active(run_dir: Path, what: str) -> None:
    """409 unless a run is still going — for the mid-flight controls (`what` names the act)."""
    if run_state(run_dir) in TERMINAL_STATES:
        raise HTTPException(409, f"run is not active; nothing to {what}")


def require_terminal(run_dir: Path, what: str) -> None:
    """409 unless a run has ended — for the controls that re-open one (`what` names the act)."""
    if run_state(run_dir) not in TERMINAL_STATES:
        raise HTTPException(409, f"run is still active — only a finished/failed/aborted "
                                 f"run {what}")


@router.get("/runs/{run_id}")
def run_detail(request: Request, run_id: str) -> dict:
    slug, run_dir = _run_dir(request, run_id)
    info = registry.read_run(run_dir, slug)
    subs = sorted(int(p.name) for p in (run_dir / "sub").iterdir()
                  if p.name.isdigit()) if (run_dir / "sub").is_dir() else []
    st = read_json(run_dir / "status.json")
    model = st.get("model") if isinstance(st, dict) else ""
    if not model:
        # pre-engine boot stub: status.json has no model yet — report the routine's
        # CONFIGURED main model instead of nothing (the run page's widget showed the
        # catalog's first entry as if it were the setting; F166, operator note 2026-07-23)
        cfg, _ = registry.load_config(run_dir.parent.parent)
        model = (cfg.models.get("main") or "") if cfg is not None else ""
    deliberation = st.get("deliberation") if isinstance(st, dict) else ""
    # the finish's own accounting, the operator's brief and the run's goals (engine/goals/goals.py),
    # from the run's status — what the run page's goal section shows for THIS run, never the
    # live routine files
    accounting = st.get("accounting") if isinstance(st, dict) else None
    # what the turn's prompt is MADE OF (D270, engine/prompt/promptsegments.py), in the composer's
    # own prompt order — the run rail's stacked bar (components/promptsegbar.js). Empty for a run
    # recorded before the measurement, so the bar's absence is the component's decision.
    segments = st.get("prompt_segments") if isinstance(st, dict) else None
    # what the run PRODUCED, as the engine collected it at the close-out
    # (engine/finish/deliverables.py) — the rail's links. Absent for a live run and for one recorded
    # before the collection, so the card's absence is the component's own decision.
    produced = st.get("deliverables") if isinstance(st, dict) else None
    brief = st.get("brief") if isinstance(st, dict) else ""
    goals = st.get("goals") if isinstance(st, dict) else None
    server = request.app.state.server
    owner = run_dir.parent.parent.parent  # run_dir = <home>/<slug>/runs/<ts>
    home = ("conversation" if owner == server.conversations_home
            else "background" if owner == server.background_home else "routine")
    # The escalation ladder's state, or None for the overwhelming majority of runs that have no
    # rung at all — the rail HIDES the card on None rather than showing an empty one. A run whose
    # ladder fired is the one that most needs saying so: a reader otherwise sees turns spent and
    # a redirected worker with nothing naming the supervisor that did it.
    ladder = ladder_rm.ladder_state(run_dir, turn=info.turn or 0)
    # D289: the seven classes of thing that might need the operator's intervention, in HIS
    # order (a)…(g) — the labelled block the run page leads its finish banner with. Folded
    # through the many-runs read model so this route and the routine cards share one stream
    # read and one memo; an empty list renders no block at all, so a run with nothing for him
    # reads exactly as before (`readmodels/attention.py`).
    attention = attention_rm.attention_for_runs(server.routines_home, [run_dir]).get(
        str(run_dir), [])
    return {"run_id": info.run_id, "routine": slug, "ts": info.ts, "state": info.state,
            "turn": info.turn, "usage": info.usage, "elapsed_s": info.elapsed_s,
            "question": info.question, "model": model, "deliberation": deliberation or "",
            "summary": info.summary, "updated": info.updated, "subruns": subs,
            "home": home, "accounting": accounting if isinstance(accounting, list) else [],
            "brief": brief or "", "goals": goals if isinstance(goals, list) else [],
            "prompt_segments": segments if isinstance(segments, dict) else {},
            "deliverables": produced if isinstance(produced, list) else [],
            "ladder": ladder, "attention": attention}


@router.get("/runs/{run_id}/transcript")
def run_transcript(request: Request, run_id: str, offset: Offset = 0,
                   sub: str | None = None) -> dict:
    """Paged transcript events. `sub` selects a subrun's transcript; a nested child is a
    slash path of subrun numbers ("2/1" = child 1 of child 2), matching sub/<n>/sub/<m>/
    on disk — the UI unfolds subrun conversations recursively with this.
    """
    import re

    _, run_dir = _run_dir(request, run_id)
    if sub is not None and not re.fullmatch(r"\d+(?:/\d+)*", sub):
        raise HTTPException(400, "sub must be a subrun number or a nested n/m/... path")
    for n in sub.split("/") if sub else []:
        run_dir = run_dir / "sub" / n
    events, new_offset = read_events(run_dir / "transcript.jsonl", offset)
    return {"events": events, "offset": new_offset}


@ws_router.websocket("/runs/{run_id}/events")
async def run_events(ws: WebSocket, run_id: str, offset: Offset = 0) -> None:
    """The run's live tail from `offset`: transcript events, state changes, then `end`."""
    def open_stream():
        try:
            _, run_dir = _run_dir(ws, run_id)
        except HTTPException as exc:   # an unknown or malformed run: the socket says "gone"
            raise LookupError(exc.detail) from exc
        return traced_run_stream(run_dir, offset, ws.app.state.server)

    await serve(ws, open_stream)


@router.get("/runs/{run_id}/phases")
def run_phases(request: Request, run_id: str) -> dict:
    """Per-phase instrumentation (turns / tokens / cost / wall-clock, plus the phase's
    `first_turn`) derived from the run's transcript — the phase-graph rail's numbers, and
    the turn each of its nodes links to.
    """
    from rsched.readmodels.run_view.phases import phase_stats

    _, run_dir = _run_dir(request, run_id)
    return {"phases": phase_stats(run_dir)}


@router.get("/runs/{run_id}/prompt-segment")
def run_prompt_segment(request: Request, run_id: str, name: str, offset: Offset = 0,
                       i: int = -1) -> dict:
    """The TEXT behind one segment of the prompt-distribution bar — what a click on it opens.

    Two segments have recorded text and the rest do not, which the payload says rather than
    implies (`readmodels/promptsegtext`): `history` and `observations` ARE the message list and
    are replayed from the transcript through the engine's own renderers, while every always-on
    section answers "text not recorded — the prompt is measured, never stored". Re-composing one
    here is not an option at any fidelity: the composing path drains a shared store and writes
    transcript events, so a GET would mutate state on every tap.

    `i` names ONE row and returns its whole text; without it the segment's rows come back
    newest-first and paged, each with the turn the transcript stamped and a token figure that
    sums to the total the bar draws.
    """
    from rsched.readmodels.run_view import promptsegtext

    _, run_dir = _run_dir(request, run_id)
    if i >= 0:
        return promptsegtext.body(run_dir, name, i)
    return promptsegtext.page(run_dir, name, offset=offset)


@router.get("/runs/{run_id}/files")
def run_files(request: Request, run_id: str) -> dict:
    """Which files the run read and wrote — per-path counts derived from the transcript
    (subruns and user slash commands included) — the rail's file-activity card.

    Each row carries `servable`: whether `run_file` below would actually open it, decided by
    the same predicate that route enforces (`web/files/servable.py`). The card renders a click only
    for a true row — before D172 every row was clickable and a file the run read from a granted
    fs root answered 400, a chip the console could never honour.

    A row on a NETWORK share is not checked here (`web/files/fileverdicts.py`): its verdict is the
    one a background job kept, and `null` while there is none, with `pending` saying a job is
    checking — statting those rows in the request took up to 74 s a card. Local rows are checked
    fresh on every call, as before.
    """
    from rsched.runs.fileactivity import file_activity
    from rsched.web.files.fileverdicts import card

    _, run_dir = _run_dir(request, run_id)
    state = request.app.state
    rows, pending = card(file_activity(run_dir), run_dir, run_dir.parent.parent, state.server,
                         state.file_checks, state.file_verdicts)
    hist = run_dir / "history"
    history = (sorted(p.name for p in hist.iterdir() if p.is_file())
               if hist.is_dir() else [])
    return {"files": rows, "history": history, "pending": pending}


@router.get("/runs/{run_id}/file")
def run_file(request: Request, run_id: str, path: str):
    """Serve ONE file from the files card / history list raw — the rail fetches it with
    the auth header and renders/downloads from a blob URL (the artifact panels' pattern).

    Scope: the RUN dir (history/, sub/, result.md), its owning routine/conversation dir, and
    the routine's EFFECTIVE READ ROOTS resolved on this call (`web/files/servable.py`). It used to
    be the first two alone, so a file the run READ from a granted fs root was listed with a
    clickable chip that answered 400 — the operator's ruling on D172 (2026-10-08): *"How can the
    file that is read be outside the routine's permitted paths? If the routine can access it, the
    Web UI should also be able to"*. Resolving the roots HERE rather than at record time is what
    makes a revoked grant stop serving. The same predicate decides which rows get a chip at all
    (`run_files`), so the console never offers a click this route cannot honour.

    A relative path is resolved against the directory of the run that TOUCHED it, which the
    file-activity read model records per row (`bases`): a child's working-dir file lives under
    `sub/<n>/`, and resolving it against the parent alone made it a dead row that 404'd while
    a sibling in the same directory opened (R1193). The recorded bases are tried first, the
    tree roots after, and every candidate still has to land inside one of them — proven
    on the file as OPENED (`artifacts.open_within`), since a run's util can rearrange these
    directories while the console looks. Served never cached, like every artifact (R1682):
    the rows are the same deliverables, rewritten in place under the same names.
    """
    from rsched.runs.fileactivity import file_activity
    from rsched.web.files.artifacts import file_response, open_within
    from rsched.web.files.servable import roots_for_run, servable

    _, run_dir = _run_dir(request, run_id)
    routine_dir = run_dir.parent.parent
    roots = roots_for_run(request.app.state.server, run_dir, routine_dir)
    rel = Path(path)
    if rel.is_absolute():
        candidates = [rel]
    else:
        bases = next((row.get("bases") or [] for row in file_activity(run_dir)
                      if row.get("path") == path), [])
        candidates = [run_dir / b / rel for b in bases if b]
        candidates += [root / rel for root in roots]
    for cand in candidates:
        try:
            resolved = cand.resolve()
        except OSError:
            continue
        if not servable(resolved, roots):
            continue
        try:
            fd = open_within(resolved, list(roots))
        except OSError:                # gone, not a regular file, or moved out from under us
            continue
        return file_response(fd, resolved.name, default_media="text/plain")
    where = "the run, its routine directory and the routine's granted read roots"
    if rel.is_absolute():
        raise HTTPException(400, f"only files under {where} are served — {path!r} is "
                                 "outside all of them")
    raise HTTPException(404, f"no file {path!r} under {where}")


@router.get("/runs/{run_id}/tree")
def run_tree(request: Request, run_id: str) -> dict:
    """The recursive sub-run tree: this run's sequential subtasks + parallel subruns, each a node
    with mode / state / live turns / allotted budget and its own children nested. A read-model
    over the on-disk sub/ transcripts (nothing is written) — the rail's decomposition view.
    """
    from rsched.readmodels.run_view.subruntree import build_tree

    _, run_dir = _run_dir(request, run_id)
    return {"tree": build_tree(run_dir)}


@router.get("/runs/{run_id}/plan")
def run_plan(request: Request, run_id: str) -> dict:
    """The run's WORKING PLAN (state/plan.md) — the living decomposition a run maintains,
    surfaced as an always-visible strip on the run view. This is the SAME store the engine
    inlines into the prompt (engine/prompt/composer.py); the strip reuses it rather than adding a
    contract. Read fresh each call so the strip tracks the run's edits. Empty when the run
    keeps no plan — a scheduled routine whose spine is its compiled recipe, or a plan the
    run deleted at finish. The owning routine/conversation dir is run_dir.parent.parent.
    """
    _, run_dir = _run_dir(request, run_id)
    plan = run_dir.parent.parent / "state" / "plan.md"
    text = plan.read_text(encoding="utf-8").strip() if plan.is_file() else ""
    return {"plan": text}


