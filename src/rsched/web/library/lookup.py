"""Which library, and which of its document directories, a request is about."""

from __future__ import annotations

from pathlib import Path

from fastapi import HTTPException, Request

from rsched.web.routines.lookup import server_of


def library_home(request: Request, *, called: str = "workflow library") -> Path:
    """The library's root, or a 503 naming it (as `called`) when it is not there to read."""
    home = server_of(request).libraries_home
    if not home.is_dir():
        raise HTTPException(503, f"{called} not found at {home} — the daemon seeds it at boot")
    return home


def docs_home(request: Request, kind: str) -> Path:
    """Where the markdown documents of `kind` live; 404 for a kind that is not one of them."""
    server = server_of(request)
    if kind == "rules":
        return server.rules_home
    if kind == "permissions":
        return server.permissions_home
    raise HTTPException(404, f"unknown library doc kind {kind!r}")
