"""Which API routers the app mounts, and in what ORDER: a path with a `{param}` segment matches a
literal sibling registered after it, so a router carrying literal sub-paths goes first.

The unauthenticated routers are mounted apart from the guarded set, so each exemption is visible
rather than a missing argument.
"""

from __future__ import annotations

from collections.abc import Sequence

from fastapi import FastAPI
from fastapi.params import Depends

from . import conversations, questions, settings, system
from .diagnostics import traces
from .fleet import (
    api_audit,
    api_changes,
    api_health,
    api_hook_activity,
    api_items,
    api_judge_evals,
    api_lanes,
    api_search,
    api_stats,
)
from .library import documents, impact, overview, workflows
from .library import playbooks as library_playbooks
from .pending import proposals, recipe_revision
from .routines import (
    cards,
    claim_screen,
    detail,
    finishline,
    gate,
    jobs,
    lifecycle,
    patch,
    patterns,
    recipe,
    reminders,
    schedule,
    webhooks,
)
from .routines import files as routine_files
from .routines import messages as routine_messages
from .routines import secrets as own_secrets
from .routines import settings as routine_settings
from .runs import control as run_control
from .runs import files as run_files
from .runs import finished as finished_runs
from .runs import messages as run_messages
from .runs import reads as run_reads
from .screens import relay

#: The routers under `/api` that require the bearer, in mounting order.
GUARDED = (
    system,
    cards, detail, recipe, jobs, lifecycle, reminders, patch, routine_files, own_secrets,
    routine_settings, patterns, gate, claim_screen,
    conversations,
    run_reads, run_files, run_messages, run_control, finished_runs,
    schedule, api_stats, api_changes, api_health, finishline, api_judge_evals, api_hook_activity,
    questions, api_audit, api_items, routine_messages, recipe_revision, proposals,
    traces, settings,
    overview, documents, impact, workflows, library_playbooks,
    api_lanes, api_search,
)


def include_api_routers(app: FastAPI, deps: Sequence[Depends]) -> None:
    """Mount every router. `deps` are the dependencies the guarded ones carry."""
    for module in GUARDED:
        app.include_router(module.router, prefix="/api", dependencies=deps)
    # Third parties call it, so the trigger's own URL token is the auth.
    app.include_router(webhooks.router, prefix="/api")
    # The sockets. An HTTP dependency fails on a websocket scope, which has no Request, so each is
    # admitted by its stream ticket inside `live/streams.serve`.
    app.include_router(run_reads.ws_router, prefix="/api")
    app.include_router(system.events.ws_router, prefix="/api")
    # The console's root files: the page has to load before it can hold a token.
    app.include_router(system.console.router)
    # A provider's redirect carries no bearer; the unguessable per-flow `state` guards it.
    app.include_router(settings.oauth.callback_router)
    # The relayed noVNC screens, outside `/api` because noVNC builds its own relative asset paths.
    # The assets keep the bearer dependency, which a screen's pass cookie also satisfies; the
    # sockets check that cookie themselves, and are a router of their own so that exemption cannot
    # spread to the assets. Minting a pass is the operator's act.
    app.include_router(relay.router, dependencies=deps)
    app.include_router(relay.ws_router)
    app.include_router(relay.pass_router, prefix="/api", dependencies=deps)
