"""Whose a user of the machine is, and where the console shows that owner."""

from __future__ import annotations

import re

import yaml

from rsched.config import ServerConfig
from rsched.core.paths import read_yaml

#: A slug the console can route to: `#/routine/…` and `#/conversations/…` accept no other.
ROUTABLE = re.compile(r"[a-z0-9-]+")


def owner_of(server: ServerConfig, home: str, slug: str) -> dict:
    """The owner of the directory `slug` in `home`: `{kind, slug, href}`, "" for no link."""
    routable = bool(ROUTABLE.fullmatch(slug))
    if home == "routines":
        return {"kind": "routine", "slug": slug,
                "href": f"#/routine/{slug}" if routable else ""}
    if home == "conversations":
        return {"kind": "conversation", "slug": slug,
                "href": f"#/conversations/{slug}" if routable else ""}
    conversation = _background_owner(server, slug)
    return {"kind": "background", "slug": slug,
            "href": f"#/conversations/{conversation}" if conversation else ""}


def _background_owner(server: ServerConfig, task: str) -> str:
    """The conversation a background task belongs to ("" when it cannot be told)."""
    try:
        cfg = read_yaml(server.background_home / task / "routine.yaml", {})
    except (OSError, yaml.YAMLError):   # a gone or broken task file only loses its link
        return ""
    owner = cfg.get("owner") if isinstance(cfg, dict) else None
    slug = str((owner or {}).get("slug") or "") if isinstance(owner, dict) else ""
    return slug if ROUTABLE.fullmatch(slug) else ""
