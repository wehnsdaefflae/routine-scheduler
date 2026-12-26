"""The `uncensored` model role a new routine is created with, read off this instance.

An unset role with no instance default (`system_uncensored_model`) means a refused turn has no
model to be retried on, and settings patterns leave the role empty. So creation fills it, from
what the instance already stands for and never from a name in this tree:

1. the value most existing routines agree on, if the catalog still serves it;
2. failing that, the catalog's one model that says it has no guardrails. With several, picking
   one would be inventing the operator's policy, so nothing is written.
"""

from __future__ import annotations

from collections import Counter

from rsched.config import ServerConfig
from rsched.config.base import UNCENSORED_OFF

from .siblings import routine_configs

#: Words providers put in the name or id of a model with its guardrails removed.
_MARKERS = ("uncensored", "abliterated", "unfiltered")


def with_uncensored(models: dict, server: ServerConfig) -> dict:
    """`models` with the gap filled, if there is one: a role already named is never touched,
    and an instance default answers for an unset role by itself (and may later change). A bare
    YAML `uncensored: off` arrives as False and names the role: switched off.
    """
    out = dict(models)
    if out.get("uncensored") is False:
        out["uncensored"] = UNCENSORED_OFF
    if server.system_uncensored_model or str(out.get("uncensored") or "").strip():
        return out
    if standard := fleet_standard(server):
        out["uncensored"] = standard
    return out


def fleet_standard(server: ServerConfig) -> str:
    """The catalog model name a new routine's `models.uncensored` should hold, or "" when the
    instance says nothing. Never a name the catalog lacks, since resolving it would end the
    run; ties go to the alphabetically first.
    """
    counts = Counter(name for _slug, cfg in routine_configs(server.routines_home)
                     if (name := _uncensored_role(cfg)) in server.models)
    if not counts:
        return _sole_catalog_candidate(server)
    most = max(counts.values())
    return min(name for name, count in counts.items() if count == most)


def _uncensored_role(cfg: dict) -> str:
    models = cfg.get("models")
    name = models.get("uncensored") if isinstance(models, dict) else None
    return name.strip() if isinstance(name, str) else ""


def _sole_catalog_candidate(server: ServerConfig) -> str:
    """The catalog's one model that says it has no guardrails, or "" for none or several."""
    hits = [name for name, model in server.models.items()
            if any(word in f"{name} {model.model}".lower() for word in _MARKERS)]
    return hits[0] if len(hits) == 1 else ""
