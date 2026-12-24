"""The resource BINDINGS a routine PATCH may set — models, efforts, connections and machines —
validated and written into the raw routine.yaml mapping.

Split out of `api_routine_patch.py` (one responsibility per file): each key here is a REPLACE
wholesale against the catalogs the instance holds, and each is popped out of `updates` so the
generic merge that follows never sees it.

A wholesale replace is what makes "clear a role" expressible, and this module is the one place
that holds BOTH the stored `models` map and the incoming one — so it is where a role the edit
DROPS can be named. It files `model_role_cleared` per dropped role (`health_vocab.py` documents
the row) and changes nothing about the clear itself.
"""

from __future__ import annotations

from rsched.health.health_events import log_health_event

from .config_fields import (
    validate_connections,
    validate_efforts,
    validate_machines,
    validate_models,
)


def cleared_roles(stored: dict | None, incoming: dict | None) -> list[tuple[str, str]]:
    """The (role, model) pairs `incoming` DROPS relative to `stored` — a role that had a model
    and is not named at all any more, or is named with an empty value.

    A `models:` PATCH replaces the mapping wholesale, so re-sending the map without a key is
    indistinguishable, in the written file, from never having set it: this comparison is the
    only moment the loss is visible.
    """
    kept = incoming or {}
    return [(role, str(model)) for role, model in (stored or {}).items()
            if model and not kept.get(role)]


def apply_bindings(server, raw: dict, updates: dict, *, slug: str) -> None:
    """Validate and write every binding key present in `updates` into `raw`, popping it.

    `slug` is the routine whose config this is — required, because a `model_role_cleared` row
    with no routine on it is unreadable on every per-routine surface.
    """
    # Models: known kinds, each a catalog model NAME. REPLACE wholesale (not merge) so blanking a
    # kind clears it back to the system_model fallback. Efforts are their own setting beside it.
    if "models" in updates:
        incoming = updates.pop("models")
        dropped = cleared_roles(raw.get("models"), incoming)
        raw["models"] = validate_models(server, incoming)
        # AFTER validation: a payload that 400s here wrote nothing, so it cleared nothing. The
        # appliers that run LATER can still refuse the patch, which the event's own paragraph
        # names as a known limit of the row.
        for role, model in dropped:
            log_health_event(server.routines_home, "model_role_cleared", routine=slug,
                             run_id="", role=role, model=model,
                             detail=f"models.{role} named {model!r} and this edit dropped the "
                                    f"key, so the role resolves to nothing; re-send it with "
                                    f"every role the routine should keep")
    if "efforts" in updates:
        raw["efforts"] = validate_efforts(updates.pop("efforts"))
    # Connections: known provider, non-empty account label; REPLACE wholesale (blanking a
    # provider clears it). Existence of the connection is NOT required — a routine may bind
    # ahead of connecting; the engine injects nothing until the account is connected.
    if "connections" in updates:
        raw["connections"] = validate_connections(updates.pop("connections"))
    # Machines: each a name in the instance catalog; REPLACE wholesale (an empty list clears
    # them). Unlike connections, we DO require catalog membership — a machine name is
    # meaningless off the catalog, and the picker only offers catalog names.
    if "machines" in updates:
        raw["machines"] = validate_machines(server, updates.pop("machines"))
