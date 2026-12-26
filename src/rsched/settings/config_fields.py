"""The check ONE config field is held to, shared by every door that writes it: the routine
PATCH, the conversation PATCH and create form, and the settings judge (`validate.py`).

Each `validate_*` raises `HTTPException` with the message the operator reads and returns the
value to write, so two doors can never disagree about a value. The two `*_picker` functions are
the read side of the same bindings: what the model and effort pickers offer.
"""

from __future__ import annotations

from fastapi import HTTPException

from rsched.config import schedule
from rsched.config.base import (
    DECISION_ROLES,
    EFFORT_LEVELS,
    MODEL_KINDS,
    ROUTINE_MODEL_ROLES,
    UNCENSORED_OFF,
)
from rsched.config.decisions import multimodal_effective
from rsched.config.routine import RoutineConfig
from rsched.config.server import ServerConfig
from rsched.connections.providers import PROVIDERS
from rsched.endpoints.window import model_window_problem
from rsched.permissions import fsroots
from rsched.reminders import curated


def validate_models(server: ServerConfig, mapping: dict | None, *,
                    stored: dict | None = None) -> dict:
    """Model-role bindings: a known role, a catalog model NAME, and a window that can run a
    turn. REPLACED wholesale, so a blanked role falls back to the instance default. The two
    DECISION roles name a decision model instead (`_decision_role_problem`).

    A role the edit leaves as `stored` has it is kept unjudged: the catalog may have lost that
    model since, and the edit is about another role.
    """
    held = stored if isinstance(stored, dict) else {}
    for kind, name in (mapping or {}).items():
        if kind not in ROUTINE_MODEL_ROLES:
            raise HTTPException(400, f"unknown model kind {kind!r} (expected one of "
                                     f"{ROUTINE_MODEL_ROLES})")
        if name and held.get(kind) == name:
            continue
        if kind in DECISION_ROLES:
            if wrong := _decision_role_problem(server, kind, name):
                raise HTTPException(400, wrong)
            continue
        if kind == "uncensored" and name == UNCENSORED_OFF:
            continue                        # referral off for this routine, whatever the default
        if not isinstance(name, str) or name not in server.models:
            raise HTTPException(400, f"models.{kind}: must be a catalog model name")
        # A model whose own output maximum fills its context window dies on its first
        # completion, so it is refused at the click.
        if problem := model_window_problem(server, name):
            raise HTTPException(400, problem)
    return dict(mapping or {})


def _decision_role_problem(server: ServerConfig, kind: str, name: object) -> str:
    """Why `name` cannot fill decision role `kind`, or "" — a decision model, and for the image
    role one that takes images.
    """
    model = server.decision_models.get(name) if isinstance(name, str) else None
    if model is None:
        return (f"models.{kind}: must be a decision model (Settings → Decision endpoints): "
                f"{', '.join(sorted(server.decision_models)) or 'none configured'}")
    if kind == "decision_media" and not multimodal_effective(
            model, server.decision_endpoints.get(model.endpoint)):
        return (f"models.{kind}: {name!r} takes text only — the image role needs one that "
                "takes images")
    return ""


def validate_efforts(mapping: dict | None) -> dict:
    """Role → reasoning effort: a CHAT role and one of `EFFORT_LEVELS`. REPLACED wholesale; a
    role left out or blanked runs at the provider's default.
    """
    out: dict = {}
    for role, level in (mapping or {}).items():
        if role not in MODEL_KINDS:
            raise HTTPException(400, f"efforts.{role}: unknown role (expected one of "
                                     f"{', '.join(MODEL_KINDS)})")
        if level in ("", None):
            continue
        if level not in EFFORT_LEVELS:
            raise HTTPException(400, f"efforts.{role}: {level!r} is not one of "
                                     f"{', '.join(EFFORT_LEVELS)}")
        out[role] = level
    return out


def validate_connections(mapping: dict | None) -> dict:
    """OAuth connection bindings `{provider: account-label}`, REPLACED wholesale. The
    connection need not exist yet: a routine may bind ahead of connecting, and the engine
    injects nothing until the account is there.
    """
    for provider, account in (mapping or {}).items():
        if provider not in PROVIDERS:
            # The settings accept is whole-draft, so this refusal takes every other kept
            # change with it: it names the field and the way out.
            raise HTTPException(400, f"connections: unknown provider {provider!r} — the known "
                                     f"providers are {', '.join(sorted(PROVIDERS))}. A mailbox "
                                     "or API reached through a util is not a connection; revert "
                                     "the Connections field to accept the rest.")
        if not isinstance(account, str) or not account:
            raise HTTPException(400, f"connections.{provider}: must be an account label "
                                     "(a string), not a scope list or an object")
    return dict(mapping or {})


def validate_machines(server: ServerConfig, names: list | None) -> list[str]:
    """Remote-machine bindings, REPLACED wholesale. Unlike connections these require catalog
    membership: a machine name off the catalog means nothing.
    """
    vals = names or []
    if not isinstance(vals, list) or any(not isinstance(n, str) for n in vals):
        raise HTTPException(400, "machines: must be a list of catalog machine names")
    for name in vals:
        if name not in server.machines:
            raise HTTPException(400, f"unknown machine {name!r} (add it in Settings → Machines)")
    return list(vals)


def validate_roots(key: str, values: list | None, *, current: list | None = None) -> list[str]:
    """One folder-grant list (`fs_read_roots`, `fs_write_roots`, a conversation's `workdir`),
    REPLACED wholesale. The judgement is `fsroots.normalize_roots` — absolute once `~`/`$VARS`
    expand, never a credential store unless already held (`current`) — which the settings judge
    calls too; this edge only turns its refusal into the 400 the page shows.
    """
    try:
        return fsroots.normalize_roots(key, values, current=current)
    except fsroots.RootGrantError as exc:
        raise HTTPException(400, str(exc)) from exc


def clean_tags(values: list | None) -> list[str]:
    """Freeform filter tags, stripped, blanks dropped."""
    return [t.strip() for t in (values or []) if isinstance(t, str) and t.strip()]


def validate_keep_runs(n: object) -> None:
    """400 unless `keep_runs` is a positive integer — a floor the patch model's `int` lacks."""
    if isinstance(n, bool) or not isinstance(n, int) or n < 1:
        raise HTTPException(400, "keep_runs must be a positive integer")


def validate_shared_reminders(server: ServerConfig, want_ids: list[str]) -> None:
    """400 unless every id names a shared reminder the library holds."""
    known = {r.id for r in curated.load_global(server.reminders_home)}
    if unknown := [r for r in want_ids if r not in known]:
        raise HTTPException(400, f"no shared reminder {', '.join(unknown)} in the library")


def friendly_cron(friendly: dict) -> str:
    """A friendly cadence as cron, or the 400 an untranslatable one is answered with."""
    try:
        return schedule.friendly_to_cron(friendly)
    except (ValueError, TypeError) as exc:     # a field of the wrong type is a 400 too
        raise HTTPException(400, f"invalid schedule: {exc}") from exc


def effort_picker(server: ServerConfig, cfg: RoutineConfig) -> dict:
    """What the effort pickers need: each chat role's level (null = the provider's default),
    the levels on offer, and the instance defaults a role naming no model of its own resolves
    to — so a picker's blank option states what the ENGINE resolves that role to.
    """
    return {"efforts": {role: cfg.efforts.get(role) or None for role in MODEL_KINDS},
            "effort_levels": list(EFFORT_LEVELS),
            "system_effort": server.system_effort or None,
            "system_tool_call_model": server.system_tool_call_model or None,
            "system_tool_call_effort": server.system_tool_call_effort or None,
            "system_uncensored_model": server.system_uncensored_model or None,
            "system_uncensored_effort": server.system_uncensored_effort or None}


def decision_picker(server: ServerConfig) -> dict:
    """What the two decision-role pickers need: every decision model with whether it takes
    images, and the instance defaults a blank role falls back to.
    """
    return {"decision_catalog": [
                {"name": m.name, "images": multimodal_effective(
                    m, server.decision_endpoints.get(m.endpoint))}
                for m in server.decision_models.values()],
            "decision_defaults": {"decision": server.decision_model or None,
                                  "decision_media": server.decision_media_model or None}}
