"""What this instance is and whether it is ready: `GET /status`, which the console, `postdeploy`
and any run may poll, and the marker that ends the first-run setup.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Request

from rsched import __version__
from rsched.config.server import ServerConfig
from rsched.config.timezone import server_tz
from rsched.engine.actions import limits
from rsched.runs import registry

from . import skew

router = APIRouter()


def _setup_marker(server: ServerConfig) -> Path | None:
    """The file whose presence says first-run setup is over; None for a config with no file."""
    return (server.source.parent / ".setup-complete") if server.source else None


def _llm_ready(server: ServerConfig) -> bool:
    """Whether the system model names a catalog model whose endpoint is configured. Creating a
    routine needs it, so the console disables that until it holds; routines pick their own models
    to run on.
    """
    model = server.models.get(server.system_model) if server.system_model else None
    return bool(model and model.endpoint in server.endpoints)


def _meta_routines(server: ServerConfig) -> list[dict]:
    """The routines tagged `meta`. They install disabled, so the console can notice that
    self-improvement is off on a fresh instance.
    """
    return [{"slug": info.slug, "enabled": info.cfg.enabled}
            for info in registry.scan(server).values() if "meta" in info.cfg.tags]


@router.get("/status")
def status(request: Request) -> dict:
    """The build and whether it is stale, readiness, the deployment's own addresses, and the
    scheduler's snapshot.
    """
    state = request.app.state
    server = state.server
    marker = _setup_marker(server)
    return {"version": __version__, "build": state.build, "server_tz": server_tz(),
            **skew.build_fields(server.source_repo, state.build),
            **skew.image_fields(server.source_repo),
            "needs_setup": not (marker and marker.exists()),
            "llm_ready": _llm_ready(server),
            # Addresses of the DEPLOYMENT, which the process cannot derive from its own bind
            # address. Always served, '' when never set: the console hides a surface whose
            # address is empty rather than link to a port nobody opened.
            "browser_view_url": server.browser_view_url,
            "public_url": server.public_url,
            "desktop_broker_url": server.desktop_broker_url,
            "desktop_view_url": server.desktop_view_url,
            "desktops": server.desktops_configured,
            "action_limits": limits.LIMITS,
            "meta_routines": _meta_routines(server), **state.scheduler.snapshot()}


@router.post("/setup/complete")
def setup_complete(request: Request) -> dict:
    """End first-run setup, whether the operator configured everything or skipped it: the console
    stops redirecting to Settings.
    """
    marker = _setup_marker(request.app.state.server)
    if marker:
        marker.write_text("done\n", encoding="utf-8")
    return {"ok": True}
