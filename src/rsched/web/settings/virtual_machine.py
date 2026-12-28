"""The settings of the instance's one virtual machine, read and changed by the operator alone:
`/api/settings` is closed to a run's token, and no `config_patch` may name one of these fields.
(`machine_network.py` is the network rule's own page; `machines.py` is the catalog of SSH hosts,
another thing.)
"""

from __future__ import annotations

import contextlib

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from rsched.config import ServerConfig
from rsched.config.store import reload_into, update_config
from rsched.sandbox.machine import settings as machine_settings

from .checks import require_loadable

router = APIRouter()


class MachineBody(BaseModel):
    """The fields to change; the others stay as they are. The network rule is replaced whole, so
    its list is never read under a mode it was not written for.
    """

    model_config = ConfigDict(extra="forbid")

    machine_network: dict | None = None         # {mode: allow|block, entries: [...]}
    machine_memory_mb: int | None = None
    machine_idle_suspend_min: int | None = None
    machine_max_screens: int | None = None
    machine_fresh_boot_h: int | None = None


def store(server: ServerConfig, updates: dict) -> None:
    """Save checked machine settings, and bring them into effect here and at the broker."""
    path = update_config(server, lambda raw: raw.update(updates))
    reload_into(server, path, *MachineBody.model_fields)
    # What the operator closes is closed now; a write that fails is the next tick's to repeat.
    with contextlib.suppress(OSError):
        machine_settings.publish(server)


def _current(server: ServerConfig) -> dict:
    return server.model_dump(mode="json", include=set(MachineBody.model_fields))


@router.get("/settings/machine")
def get_machine(request: Request) -> dict:
    """Every setting as it is in effect. `machine_network` is null when the rule in the file
    cannot be read, and then nothing runs in the machine.
    """
    return _current(request.app.state.server)


@router.put("/settings/machine")
def set_machine(request: Request, body: MachineBody) -> dict:
    """Save the sent fields, all or none, in the spelling the loader reads them in; a 400 names
    everything that is wrong. Answers the settings now in effect.
    """
    server = request.app.state.server
    # A null is what the read answers for a rule that cannot be read: sent back, it is no setting
    # to keep, and passing over it would answer ok with the broken rule still in place.
    if empty := sorted(name for name in body.model_fields_set if getattr(body, name) is None):
        raise HTTPException(400, f"{', '.join(empty)}: null is no value — send the whole setting, "
                                 "or leave it out to keep it as it is")
    sent = body.model_dump(exclude_unset=True)
    if not sent:
        return {"ok": True, "updated": [], "settings": _current(server)}
    require_loadable(ServerConfig, sent)
    updates = ServerConfig.model_validate(sent).model_dump(mode="json", include=set(sent))
    store(server, updates)
    return {"ok": True, "updated": list(sent), "settings": _current(server)}
