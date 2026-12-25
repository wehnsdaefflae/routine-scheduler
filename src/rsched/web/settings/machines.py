"""The machine catalog's routes: CRUD over config.yaml's `machines` block, plus a host-key scan
and a live reachability test. Both run the reserved `remote` util, the very code a run uses, so
what Settings proves is what a routine gets. A machine names its login key by `key_var`; the
key itself is in the Secrets store and no answer here carries it.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from rsched.config import MachineConfig, ServerConfig
from rsched.config.store import rewrite_block
from rsched.execution import utils_run
from rsched.machines import bindings, privilege
from rsched.machines.remote import REMOTE_UTIL
from rsched.sandbox import sandbox
from rsched.secrets import store as secret_store

from .checks import found

router = APIRouter()

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")   # catalog key = the name routines bind


def _machine_view(server: ServerConfig, mac: MachineConfig, have_keys: set[str]) -> dict:
    """The row: public metadata plus what the box last said about its login's rights —
    `privileged` is None until a test probed it, which counts as root.
    """
    view = bindings.machine_public(
        mac, name=mac.name, key_set=bool(mac.key_var and mac.key_var in have_keys))
    probed = privilege.load(server.routines_home, mac.name, mac)
    return {**view, "privileged": None if probed is None else probed["privileged"],
            "privilege_why": "" if probed is None else str(probed.get("why") or "")}


@router.get("/settings/machines")
def list_machines(request: Request) -> dict:
    """The catalog, for the Settings card and the routine binding picker. Each entry says
    whether its `key_var` secret is set, never the value.
    """
    server = request.app.state.server
    have = set(secret_store.load_secrets())
    return {"machines": [_machine_view(server, m, have) for m in server.machines.values()]}


def _rewrite(request: Request, mutate: Callable[[dict], None]) -> dict:
    """One save of the `machines` block, answered with the loader's problems."""
    return {"ok": True, "problems": rewrite_block(
        request.app.state.server, "machines", mutate, "machines")}


class MachineBody(BaseModel):
    name: str
    host: str = ""
    user: str = ""
    port: int = 22
    key_var: str = ""
    host_key: str = ""
    share: str = ""       # remote dir to mount at <routine>/mnt/<name>/ when bound (sshfs)
    workdir: str = ""
    description: str = ""
    tags: list[str] = []
    exclusive: bool = False   # one job at a time: `remote submit` queues instead of launching


@router.put("/settings/machines/{name}")
def upsert_machine(request: Request, body: MachineBody, name: str) -> dict:
    """Add or edit the catalog machine `name`. A field the request SENDS replaces what
    config.yaml holds (sent empty, it is cleared) and a field it leaves out is KEPT: the
    form has no control for `exclusive`, and a default written in its place would end the
    machine's one-job-at-a-time queue.
    """
    if not _NAME_RE.match(name):
        raise HTTPException(400, "machine name must be lowercase [a-z0-9] with - or _")
    if not body.host.strip() or not body.user.strip():
        raise HTTPException(400, "host and user are required")
    sent = body.model_dump(include=body.model_fields_set - {"name"})

    def mutate(machines: dict) -> None:
        kept = {k: v for k, v in (machines.get(name) or {}).items() if k not in sent}
        machines[name] = {**kept, **{k: v for k, v in sent.items()
                                     if v not in ("", None) and v != []}}

    return _rewrite(request, mutate)


@router.delete("/settings/machines/{name}")
def delete_machine(request: Request, name: str) -> dict:
    """Remove a catalog machine. A routine still bound to it simply resolves to nothing at run
    time, as a connection bound ahead of being made does, so bindings are not searched.
    """
    found(request.app.state.server.machines, name, "machine")
    return _rewrite(request, lambda machines: machines.pop(name, None))


def _run_remote(server: ServerConfig, args: list[str],
                extra_secrets: dict[str, str]) -> tuple[int, str, str]:
    """Run the reserved `remote` util from the daemon/web process (base sandbox policy — no run
    filesystem roots; the util only needs the network its `net:` line declares).
    """
    return utils_run.run_util(server.libraries_home, REMOTE_UTIL, args, timeout=90,
                              policy=sandbox.base_policy(server), extra_secrets=extra_secrets)


def _parse_util_json(code: int, out: str, err: str) -> dict:
    """The util's `--json` answer marked `ok`, or `ok: false` with why there is none."""
    if code != 0:
        return {"ok": False, "error": (err.strip() or out.strip()
                                       or f"remote util exited {code}")}
    try:
        return {"ok": True, **json.loads(out)}
    except (ValueError, TypeError):
        return {"ok": False, "error": f"could not parse remote util output: {out[:300]}"}


class ScanBody(BaseModel):
    host: str
    port: int = 22


@router.post("/settings/machines/scan")
async def scan_host(request: Request, body: ScanBody) -> dict:
    """Read a host's public key line for pinning — the operator reviews it and saves it into the
    machine's `host_key`. The ONE step that verifies no pinned key (it bootstraps the pin), so it
    is Settings-only, never something a run does.
    """
    server = request.app.state.server
    if not body.host.strip():
        raise HTTPException(400, "host is required")
    args = ["scan-host", body.host.strip(), "--port", str(body.port), "--json"]
    return await asyncio.to_thread(lambda: _parse_util_json(*_run_remote(server, args, {})))


@router.post("/settings/machines/{name}/test")
async def test_machine(request: Request, name: str) -> dict:
    """Connect to a catalog machine and run `true` — the exact host-key-pinned, keyed path a run
    uses. Surfaces resolution warnings (unset key_var, missing host_key) alongside the result.
    A reachable box is then asked who its login is (`privilege.probe`): a root login
    puts every routine bound to it under the root command check.
    """
    server = request.app.state.server
    found(server.machines, name, "machine")
    env, warnings = bindings.machines_for_routine([name], server.machines)

    def call() -> dict:
        result = _parse_util_json(*_run_remote(server, ["test", name, "--json"], env))
        result["warnings"] = warnings
        if result.get("ok"):
            probed = privilege.probe(server, name)
            result |= {"privileged": probed["privileged"], "privilege_why": probed["why"]}
        return result

    return await asyncio.to_thread(call)
