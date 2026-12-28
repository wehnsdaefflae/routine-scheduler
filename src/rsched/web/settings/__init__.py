"""The console's Settings routes: one router per concern, assembled into the single
`/settings` router the app mounts. A catalog block (`endpoints`, `models`, `decisions`,
`machines`) has its own CRUD; `server`, `role_models`, `virtual_machine` and
`machine_network` hold the instance's own fields.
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
    machine_network,
    machines,
    models,
    role_models,
    secrets,
    server,
    source,
    virtual_machine,
)

router = APIRouter(tags=["settings"])
for _mod in (endpoints, endpoint_credits, endpoint_probe, models, role_models, decisions,
             source, github, oauth, connections_card, machines, machine_access, secrets,
             server, virtual_machine, machine_network, restart, pause):
    router.include_router(_mod.router)
