"""Settings API package: one focused router per concern (endpoints, source, github,
secrets, the server runtime knobs, restart), assembled here into the single /settings
router that app.py mounts. The library repository has NO settings surface — it is
managed exclusively by the library-sync routine.
"""

from __future__ import annotations

from fastapi import APIRouter

from rsched.connections import github
from rsched.web.connections import oauth, oauth_scopes
from rsched.web.control import pause, restart

from . import (
    decisions,
    endpoint_probe,
    endpoints,
    machine_access,
    machines,
    modelrow,
    secrets,
    server,
    serverpatch,
    source,
    system_models,
)

router = APIRouter(tags=["settings"])
for _mod in (endpoints, endpoint_probe, decisions, source, github, oauth, oauth_scopes,
             machines, machine_access, modelrow, secrets,
             server, serverpatch, restart, pause, system_models):
    router.include_router(_mod.router)
