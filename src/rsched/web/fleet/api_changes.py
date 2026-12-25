"""The Changes endpoints — the DEVELOPMENT view's data: what changed in each routine and whether
it helped, and how each model served it (`measures/changes`).

Read-only and open to the routine token: a maintenance routine reads these to propose a pending
change. The console keeps production and development apart, so the production routine page
carries one line about any of it, `GET /changes/{slug}/summary`.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request

from rsched.core.ids import is_slug
from rsched.measures.changes import contracts, effects
from rsched.measures.changes.model_fit import model_fit
from rsched.measures.outcome_series import DEFAULT_WEEKS, review
from rsched.measures.run_health import recipe_regression
from rsched.readmodels.costs.per_run import cost_profile
from rsched.runs.registry import load_config

router = APIRouter(tags=["changes"])

#: The longest window `/changes/{slug}/outcome` reads; a request outside 1..this is clamped.
MAX_OUTCOME_WEEKS = 52


def _routine_home(request: Request, slug: str) -> Path:
    """The routines home, once `slug` is known to name a routine there — 400/404 otherwise."""
    if not is_slug(slug):
        raise HTTPException(400, "not a routine slug")
    home: Path = request.app.state.server.routines_home
    if not (home / slug / "routine.yaml").is_file():
        raise HTTPException(404, f"no routine {slug!r}")
    return home


@router.get("/changes")
def fleet_changes(request: Request) -> dict:
    """The fleet: engine releases judged across the routines they reached, model and rule
    changes rolled up across routines, the fleet week by week, and one line per routine with a
    measured change. `archived` names the routines that are gone but whose runs the fleet
    readings still count (`fleet/incarnations.py`).
    """
    home = request.app.state.server.routines_home
    data = effects.changes(home)
    return {"releases": data["releases"], "fleet": data["fleet"], "timeline": data["timeline"],
            "archived": data["archived"], "routines": effects.routine_summaries(home),
            "measured_runs": data["measured_runs"]}


@router.get("/changes/{slug}")
def routine_changes(request: Request, slug: str) -> dict:
    """One routine: its `changes`, newest first, each with its windows, signals and verdict; the
    `contracts` it declared, each scored against the signature it named; its own weeks; its
    runs grouped by the model, effort and deliberation that served them; and `evaluable`,
    whether its CURRENT recipe version has been measured yet.

    `evaluable` is for a proposer deciding whether to edit the recipe again: an edit made before
    the previous one has runs destroys its own evidence. The contracts ride here because a
    contract's verdict is only readable beside the general one — a change can move everything
    it aimed at and still cost more per run.
    """
    home = _routine_home(request, slug)
    return {"routine": slug, "changes": effects.changes(home)["routines"].get(slug, []),
            "timeline": effects.routine_timeline(home, slug),
            "evaluable": effects.evaluable(home, slug),
            "contracts": contracts.score(home, slug),
            "model_fit": model_fit(home, slug)}


@router.get("/changes/{slug}/outcome")
def routine_outcome(request: Request, slug: str, weeks: int = DEFAULT_WEEKS) -> dict:
    """What the routine EXISTS to produce, against what it cost (`measures/outcome_series.py`):
    per declared measure what moved over the last `weeks`, the window's runs, volume and notional
    dollars, and the run-by-run series. Nothing the routine says about itself is read.
    """
    home = _routine_home(request, slug)
    cfg, _problems = load_config(home / slug)
    if cfg is None:
        raise HTTPException(409, f"{slug}: routine.yaml does not load")
    return review(home, cfg, weeks=max(1, min(weeks, MAX_OUTCOME_WEEKS)))


@router.get("/changes/{slug}/cost")
def routine_cost(request: Request, slug: str) -> dict:
    """What ONE run of the routine costs (`readmodels/costs/per_run.py`): `typical` over its
    last `typical_window` runs, the `baseline`/`recent` window pair behind the flag with their
    `runs_detail`, and the `trend`.

    Every figure is BOUNDED to recent runs, so none of them answers for a release the routine
    no longer runs; `typical.runs` against `runs` says how much of its history the median rests
    on.
    """
    return cost_profile(_routine_home(request, slug), slug)


@router.get("/changes/{slug}/summary")
def routine_summary(request: Request, slug: str) -> dict:
    """The production routine page's ONE development line: how many measured changes the
    routine has, the newest one's verdict and when it came, and `recipe_regression` — the
    version and subject of its newest recipe change while that is flagged, else null.
    """
    home = _routine_home(request, slug)
    changes = effects.changes(home)["routines"].get(slug, [])
    newest = changes[0] if changes else None
    reg = recipe_regression(request.app.state.server, home / slug, slug)
    return {"routine": slug, "changes": len(changes),
            "latest": newest["verdict"] if newest else None,
            "at": newest["at"] if newest else None,
            "recipe_regression": ({"short": reg.get("short", ""), "subject": reg.get("subject", "")}
                                  if reg.get("flagged") else None)}
