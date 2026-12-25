"""Which server, and which routine, a request is about.

Handlers under `/routines/{slug}` start from `routine_info`, so an unknown slug is the same 404
everywhere. It answers for the routines home alone: a conversation is found by
`conversations_common.conversation_info`, never through here.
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
