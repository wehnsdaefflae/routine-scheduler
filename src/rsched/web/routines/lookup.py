"""Which server, and which routine or conversation, a request is about.

A handler starts from `routine_info` or `conversation_info`, so an unknown slug is the same 404
everywhere. Each answers for its own home alone: the two may share a slug.
"""

from __future__ import annotations

from fastapi import HTTPException, Request

from rsched.config import ServerConfig
from rsched.runs import registry


def server_of(request: Request) -> ServerConfig:
    return request.app.state.server


def catalog(request: Request) -> dict[str, registry.RoutineInfo]:
    """Every routine by slug. Walks the whole home: for one routine use `routine_info`."""
    return registry.scan(server_of(request))


def find_routine(server: ServerConfig, slug: str) -> registry.RoutineInfo:
    """One routine, read directly rather than by a catalog walk, or the 404."""
    info = registry.info(server, server.routines_home, slug)
    if info is None:
        raise HTTPException(404, f"no routine {slug!r}")
    return info


def routine_info(request: Request, slug: str) -> registry.RoutineInfo:
    return find_routine(server_of(request), slug)


def conversation_info(request: Request, slug: str) -> registry.RoutineInfo:
    """One conversation's catalog entry, or the 404."""
    server = server_of(request)
    info = registry.info(server, server.conversations_home, slug)
    if info is None:
        raise HTTPException(404, f"no conversation {slug!r}")
    return info
