"""Which run a request is about, and whether it is still going.

A run id names a run in any of the three homes: a conversation's or a detached task's run is a
run like any other. Every route on one run starts from `find_run`, so an unknown id is the same
404 everywhere, and the guards read one status the same way.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import HTTPException
from starlette.requests import HTTPConnection

from rsched.core.ids import parse_run_id
from rsched.core.paths import read_json
from rsched.runs import registry
from rsched.runs.registry import TERMINAL_STATES


def find_run(request: HTTPConnection, run_id: str) -> tuple[str, Path]:
    """The run's slug and its directory, or a 400 for a malformed id and a 404 for an unknown
    one. Takes a websocket too.
    """
    try:
        slug, ts = parse_run_id(run_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    for home in registry.all_homes(request.app.state.server):
        run_dir = home / slug / "runs" / ts
        if run_dir.is_dir():
            return slug, run_dir
    raise HTTPException(404, f"no run {run_id!r}")


def owner_dir(run_dir: Path) -> Path:
    """The routine, conversation or task directory a run belongs to: `<owner>/runs/<ts>`."""
    return run_dir.parent.parent


def read_status(run_dir: Path) -> dict:
    """The run's status.json, or {} when there is none to read."""
    status = read_json(run_dir / "status.json")
    return status if isinstance(status, dict) else {}


def run_state(run_dir: Path) -> str | None:
    """The run's state, or None for a run with no readable status."""
    return read_status(run_dir).get("state")


def require_active(run_dir: Path, what: str) -> None:
    """409 once a run has ended (`what` names the act there is nothing left to do it to)."""
    if run_state(run_dir) in TERMINAL_STATES:
        raise HTTPException(409, f"run is not active; nothing to {what}")


def require_terminal(run_dir: Path, what: str) -> None:
    """409 until a run has ended (`what` names the act only an ended run allows)."""
    if run_state(run_dir) not in TERMINAL_STATES:
        raise HTTPException(409, f"run is still active — only a finished/failed/aborted "
                                 f"run {what}")
