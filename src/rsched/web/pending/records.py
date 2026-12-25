"""The proposal an act on the Decisions page names."""

from __future__ import annotations

from fastapi import HTTPException

from rsched.config import ServerConfig
from rsched.messages import pending


def standing(server: ServerConfig, pid: str) -> dict:
    """The proposal `pid` while nobody has decided it, or a 404."""
    rec = pending.load(server.routines_home, pid)
    if rec is None:
        raise HTTPException(404, f"no pending creation {pid!r}")
    return rec
