"""The Changes endpoints — the DEVELOPMENT view's data: what changed in each routine and whether
it helped (measures/change_effects.py), and how each model served it (measures/model_fit.py).

Read-only and open to the routine token: the config-optimizer reads these to propose a pending
change, the way every maintenance routine reads the console's read models.

The console keeps production and development apart (operator, 2026-10-08): the fleet view is
#/changes, one routine's is #/changes/<slug>, and the PRODUCTION routine page carries exactly one
line about any of it — `GET /changes/{slug}/summary`, small enough to re-read when that routine's
run finishes.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request

from rsched.core.ids import is_slug
from rsched.measures import change_contracts, change_effects
from rsched.measures.model_fit import model_fit
from rsched.measures.outcome_series import DEFAULT_WEEKS, review
from rsched.measures.run_health import recipe_regression
from rsched.readmodels.costs.cost_profile import cost_profile

router = APIRouter(tags=["changes"])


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
    readings still count (fleet/incarnations.py).
    """
    home = request.app.state.server.routines_home
    data = change_effects.changes(home)
    return {"releases": data["releases"], "fleet": data["fleet"], "timeline": data["timeline"],
            "archived": data["archived"], "routines": change_effects.summary(home),
            "measured_runs": data["measured_runs"]}


@router.get("/changes/{slug}")
def routine_changes(request: Request, slug: str) -> dict:
    """One routine: its changes, newest first, each with its windows, signals and verdict, the
    CONTRACTS it declared with each one's targeted verdict, its own weeks (the fleet timeline's
    reading with the routine as its fleet), its runs grouped by the model, effort and
    deliberation that served them, and whether its CURRENT recipe version has been measured yet
    (`evaluable`).

    `evaluable` is for a proposer deciding whether to edit this routine's recipe again: the
    median recipe version gets two runs, so most recipe changes can never be judged, and an
    editor that re-edits before the previous edit has runs destroys its own evidence. It counts
    runs on the recipe commit the routine's git history names, and carries the newest change's
    own reading beside it, since a model or rule change opens a window the recipe did not.
    """
    home = _routine_home(request, slug)
    return {"routine": slug, "changes": change_effects.changes(home)["routines"].get(slug, []),
            "timeline": change_effects.routine_timeline(home, slug),
            "evaluable": change_effects.evaluable(home, slug),
            # the CONTRACTS this routine declared, each scored against the signature it named
            # rather than against the general signals (measures/change_contracts.py). They
            # ride HERE rather than on a route of their own because a contract's verdict is only
            # readable beside the general one: a change can move everything it aimed at and
            # still cost more per run, and the two readings disagreeing is the finding. A
            # routine that has declared none reads as an empty list, which is the ordinary case
            # until a proposer writes them.
            "contracts": change_contracts.score(home, slug),
            "model_fit": model_fit(home, slug)}


@router.get("/changes/{slug}/outcome")
def routine_outcome(request: Request, slug: str, weeks: int = DEFAULT_WEEKS) -> dict:
    """What the routine EXISTS to produce, against what it cost (measures/outcome_series.py):
    per declared measure what moved over the last `weeks`, the window's runs, volume and notional
    dollars, and the run-by-run series. Nothing the routine says about itself is read.
    """
    from rsched.runs.registry import load_config

    home = _routine_home(request, slug)
    cfg, _problems = load_config(home / slug)
    if cfg is None:
        raise HTTPException(409, f"{slug}: routine.yaml does not load")
    return review(home, cfg, weeks=max(1, min(weeks, 52)))


@router.get("/changes/{slug}/cost")
def routine_cost(request: Request, slug: str) -> dict:
    """What ONE run of the routine costs (readmodels/costs/cost_profile.py, D163): `typical` over
    every run — the figure a budget is set in — the `baseline`/`recent` window pair behind the
    flag with their `runs_detail`, and `trend` as `recent_trend` returned it.

    `mixed_accounting` and `integrity` ride along and are NOT optional for a consumer: a window
    whose rows the R3112 accounting defect understated (closed in 0.494.0, detected here by
    arithmetic rather than by a release date) compares two different quantities, and rendering
    its median as one figure shows a cost improvement nobody made.
    """
    home = _routine_home(request, slug)
    return cost_profile(home, slug)


@router.get("/changes/{slug}/summary")
def routine_summary(request: Request, slug: str) -> dict:
    """The production routine page's ONE development line: how many measured changes the
    routine has, the newest one's verdict and when it came, and the recipe-health regression
    flag on its newest recipe change (`recipe_regression`: the version and its subject while
    flagged, else null). Everything behind those numbers lives at #/changes/<slug>.
    """
    home = _routine_home(request, slug)
    chs = change_effects.changes(home)["routines"].get(slug, [])
    reg = recipe_regression(request.app.state.server, home / slug, slug)
    return {"routine": slug, "changes": len(chs),
            "latest": chs[0]["verdict"] if chs else None,
            "at": chs[0]["at"] if chs else None,
            "recipe_regression": ({"short": reg.get("short", ""), "subject": reg.get("subject", "")}
                                  if reg.get("flagged") else None)}
