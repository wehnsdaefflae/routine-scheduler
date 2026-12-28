"""What the console reads about runs: the index, one run's detail, its transcript (paged, and
live over a WebSocket) and the read models derived from it. Nothing here writes. A run's files
are `files`'s.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, WebSocket

from rsched.config import ServerConfig
from rsched.core.ids import is_slug
from rsched.messages import channels, inbox
from rsched.readmodels import attention
from rsched.readmodels.claims.audit import audit
from rsched.readmodels.decisions import prospects
from rsched.readmodels.run_view import ladder, segment_text
from rsched.readmodels.run_view.phases import phase_stats
from rsched.readmodels.run_view.subruntree import build_tree
from rsched.runs import registry
from rsched.runs.transcript import read_events
from rsched.web.live.streams import serve, traced_run_stream

from .lookup import find_run, owner_dir, read_status

router = APIRouter(tags=["runs"])
#: The live tail's own router, mounted without the bearer dependency, which fails on a websocket
#: scope: `streams.serve` admits it by its stream ticket instead.
ws_router = APIRouter(tags=["runs"])

#: A transcript byte offset. Only ever one the server handed out, so never negative.
Offset = Annotated[int, Query(ge=0)]


@router.get("/runs")
def run_index(request: Request, routine: str | None = None,
              limit: Annotated[int, Query(ge=1)] = 30) -> list[dict]:
    """Recent runs, newest first: of every routine, or of the one `routine` names, which may be
    a conversation or a detached task. The slug is checked because it is joined onto each home.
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


def _home_kind(server: ServerConfig, owner: Path) -> str:
    """Which home a run's owner lives in, in the word the run page uses for it."""
    return {server.conversations_home: "conversation",
            server.background_home: "background"}.get(owner.parent, "routine")


def _main_model(status: dict, owner: Path) -> str:
    """The run's own main model, or the configured one while the status names none yet."""
    if model := status.get("model"):
        return model
    cfg, _ = registry.load_config(owner)
    return (cfg.models.get("main") or "") if cfg is not None else ""


@router.get("/runs/{run_id}")
def run_detail(request: Request, run_id: str) -> dict:
    """Everything the run page shows beside the transcript.

    What the run recorded about itself (goals, brief, accounting, deliverables, prompt segments)
    comes from its own status, never from the routine's live files, and is empty for a run that
    recorded none. `ladder` is None for a run with no supervisory rung, and `attention` lists
    what may need the operator; the page hides the card for either when empty.
    """
    slug, run_dir = find_run(request, run_id)
    owner = owner_dir(run_dir)
    server = request.app.state.server
    info = registry.read_run(run_dir, slug)
    status = read_status(run_dir)

    def recorded(key: str, kind: type[list | dict]) -> list | dict:
        value = status.get(key)
        return value if isinstance(value, kind) else kind()

    children = run_dir / "sub"
    return {"run_id": info.run_id, "routine": slug, "ts": info.ts, "state": info.state,
            "turn": info.turn, "usage": info.usage, "elapsed_s": info.elapsed_s,
            "question": prospects.fitness(server, info.question),
            "model": _main_model(status, owner),
            "deliberation": status.get("deliberation") or "",
            "summary": info.summary, "updated": info.updated,
            "subruns": (sorted(int(p.name) for p in children.iterdir() if p.name.isdigit())
                        if children.is_dir() else []),
            "home": _home_kind(server, owner),
            "accounting": recorded("accounting", list),
            "brief": status.get("brief") or "", "goals": recorded("goals", list),
            "prompt_segments": recorded("prompt_segments", dict),
            "deliverables": recorded("deliverables", list),
            "ladder": ladder.ladder_state(run_dir, turn=info.turn or 0),
            "attention": attention.attention_for_runs(server.routines_home, [run_dir]).get(
                str(run_dir), [])}


@router.get("/runs/{run_id}/transcript")
def run_transcript(request: Request, run_id: str, offset: Offset = 0,
                   sub: str | None = None) -> dict:
    """Transcript events from `offset`, and the offset to ask for next. `sub` selects a child
    run's transcript; a nested one is a slash path of child numbers ("2/1" = child 1 of child 2).
    """
    _, run_dir = find_run(request, run_id)
    if sub is not None and not re.fullmatch(r"\d+(?:/\d+)*", sub):
        raise HTTPException(400, "sub must be a child run number or a nested n/m/... path")
    for n in sub.split("/") if sub else []:
        run_dir = run_dir / "sub" / n
    events, new_offset = read_events(run_dir / "transcript.jsonl", offset)
    return {"events": events, "offset": new_offset}


@ws_router.websocket("/runs/{run_id}/events")
async def run_events(ws: WebSocket, run_id: str, offset: Offset = 0) -> None:
    """The run's live tail from `offset`: transcript events, state changes, then `end`."""
    def open_stream():
        try:
            _, run_dir = find_run(ws, run_id)
        except HTTPException as exc:   # an unknown or malformed run: the socket says "gone"
            raise LookupError(exc.detail) from exc
        return traced_run_stream(run_dir, offset, ws.app.state.server)

    await serve(ws, open_stream)


@router.get("/runs/{run_id}/phases")
def run_phases(request: Request, run_id: str) -> dict:
    """Turns, tokens, cost and wall-clock per phase, and the turn each phase began at."""
    _, run_dir = find_run(request, run_id)
    return {"phases": phase_stats(run_dir)}


@router.get("/runs/{run_id}/prompt-segment")
def run_prompt_segment(request: Request, run_id: str, name: str, offset: Offset = 0,
                       i: int = -1) -> dict:
    """The text behind one segment of the prompt-distribution bar: its rows, newest first and
    paged, or the whole text of row `i`.

    Only `history` and `observations` have recorded text; the payload says so for the others.
    They are never re-composed here, because composing a prompt writes state.
    """
    _, run_dir = find_run(request, run_id)
    if i >= 0:
        return segment_text.body(run_dir, name, i)
    return segment_text.page(run_dir, name, offset=offset)


@router.get("/runs/{run_id}/tree")
def run_tree(request: Request, run_id: str) -> dict:
    """The run's children, nested: each with its mode, state, turns and allotted budget."""
    _, run_dir = find_run(request, run_id)
    return {"tree": build_tree(run_dir)}


@router.get("/runs/{run_id}/plan")
def run_plan(request: Request, run_id: str) -> dict:
    """The working plan (`state/plan.md`) the run maintains, the same file the engine puts into
    the prompt. Empty when the run keeps none.
    """
    _, run_dir = find_run(request, run_id)
    plan = owner_dir(run_dir) / "state" / "plan.md"
    text = plan.read_text(encoding="utf-8").strip() if plan.is_file() else ""
    return {"plan": text}


@router.get("/runs/{run_id}/unread")
def run_unread(request: Request, run_id: str) -> dict:
    """What a person sent to this run that no run has read yet, oldest first. A message waits in
    the inbox of the run's owner, so it is the NEWEST run's; an older run's page lists none.
    """
    slug, run_dir = find_run(request, run_id)
    owner = owner_dir(run_dir)
    newest = registry.newest_run(owner, slug)
    if newest is None or newest.ts != run_dir.name:
        return {"unread": []}
    return {"unread": [{"text": str(obj.get("text") or ""), "ts": str(obj.get("ts") or "")}
                       for _path, obj in inbox.queued(owner)
                       if obj is not None and obj.get("via") in channels.USER_MESSAGE_VIAS]}


@router.get("/runs/{run_id}/claims")
def run_claims(request: Request, run_id: str) -> dict:
    """The run's execution-claim audit, unchanged: claims with verdicts, the rejections, the
    coverage limits and how much was read.

    A route of its own because it parses the whole transcript, which the polled detail must not
    pay for. `unsupported` speaks about these records only, never that an effect did not happen;
    `coverage` and `records` travel along so the panel can say so.
    """
    _, run_dir = find_run(request, run_id)
    return audit(run_dir)
