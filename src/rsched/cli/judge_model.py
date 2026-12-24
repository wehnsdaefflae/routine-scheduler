"""What `rsched validate` says about the model behind a routine's claim judge.

The judge checks each claim a finish makes, on the routine's `tool_call` role. Both notes are
reported and never counted: which model may judge which is the operator's call about this
instance's providers and budget.
"""

from __future__ import annotations

from rsched.config import ServerConfig
from rsched.config.base import role_default_model
from rsched.measures import judgeevals


def _resolved(server: ServerConfig, models: dict[str, str], role: str) -> str:
    """The catalog name a role runs on: its own, else the instance default for that role, by the
    same function the engine resolves it with.
    """
    return models.get(role) or role_default_model(server, role)[0]


def shared_model_note(server: ServerConfig, models: dict[str, str]) -> str | None:
    """One line when the judge runs on the model that made the claims, so its second opinion
    shares the first one's blind spots. Two catalog names for one provider model are one model;
    a name missing from the catalog is `rolechecks.roles_problem`'s to report.
    """
    main, judge = _resolved(server, models, "main"), _resolved(server, models, "tool_call")
    catalog = server.models
    if main not in catalog or judge not in catalog:
        return None
    if catalog[main].model != catalog[judge].model:
        return None
    unset = not models.get("tool_call") and not models.get("main") and main == judge
    how = ("both unset, so both run the system model" if unset
           else f"main {main!r}, tool_call {judge!r}")
    return (f"the claim verifier judges with the model that made the claims "
            f"({catalog[main].model}; {how}) — a second opinion from the same model shares its "
            "blind spots; set models.tool_call to a different model to make it independent")


def unscored_note(server: ServerConfig, models: dict[str, str]) -> str | None:
    """One line when the judge eval set is large enough to measure a model and the one this
    routine judges with has not passed it. Silent while the set is too small: an unmeasurable
    model is not a failed one.
    """
    labelled = [r for r in judgeevals.labels(server.routines_home).values()
                if r["label"] in ("judge", "run")]
    if len(labelled) < judgeevals.MIN_LABELLED:
        return None
    judge = _resolved(server, models, "tool_call")
    scored = judgeevals.latest_score(server.routines_home, judge)
    if scored and scored.get("passed"):
        return None
    how = (f"scored {scored['agreement']:.0%} on {scored['ts'][:10]}" if scored
           else "never scored")
    return (f"the claim verifier's model {judge!r} has not passed the judge eval set ({how}) — "
            f"run `rsched judge-evals score --model {judge}` before trusting its objections")
