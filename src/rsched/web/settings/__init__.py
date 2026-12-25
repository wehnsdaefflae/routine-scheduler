"""The console's Settings routes: one router per concern, assembled into the single
`/settings` router the app mounts. A catalog block (`endpoints`, `models`, `decisions`,
`machines`) has its own CRUD; `server` and `role_models` hold the instance's scalar fields.
Every save goes through `config.store`. The library repository has no settings surface: the
library-sync routine manages it.
"""

from __future__ import annotations

from fastapi import APIRouter

from rsched.connections import github
from rsched.web.connections import card as connections_card
from rsched.web.connections import oauth
from rsched.web.control import pause, restart

from . import (
    decisions,
    endpoint_credits,
    endpoint_probe,
    endpoints,
    machine_access,
    machines,
    models,
    role_models,
    secrets,
    server,
    source,
)

router = APIRouter(tags=["settings"])
for _mod in (endpoints, endpoint_credits, endpoint_probe, models, role_models, decisions,
             source, github, oauth, connections_card, machines, machine_access, secrets,
             server, restart, pause):
    router.include_router(_mod.router)
