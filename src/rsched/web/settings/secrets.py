"""The central secrets store's routes. Values are WRITE-ONLY: every answer carries names, never
a value. A secret whose value is a JSON object is a map the console edits one entry at a time;
the merge happens here, so the other entries never travel to the browser.
"""

from __future__ import annotations

import json
import os

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from rsched.connections.providers import connection_token_vars
from rsched.library import reads
from rsched.machines.bindings import machine_env_vars
from rsched.secrets import store as secret_store

router = APIRouter()


@router.get("/settings/secrets")
def list_secrets(request: Request) -> dict:
    """The store's names, the entry names inside each JSON-map secret, and what the installed
    utils still need.
    """
    store = secret_store.load_secrets()
    # A util's env starts from the daemon's own, so a variable set there reaches the util too
    # and counts as set, though only the store can be written here.
    provisioned = set(store) | {name for name, value in os.environ.items() if value}
    maps = {key: sorted(entries) for key, raw in store.items()
            if (entries := _parse_map(raw)) is not None}
    return {"keys": sorted(store), "maps": maps,
            "needed": _needed(reads.utils(request.app.state.server.libraries_home), provisioned),
            "path": str(secret_store.secrets_path())}


def _needed(utils: list[dict], provisioned: set[str]) -> list[dict]:
    """One row per secret an installed util declares, saying whether it is set. A secret is
    optional only when EVERY util declaring it says so; `usage` and `doc` are the first one's,
    so the form can show the format a structured value takes.

    A variable the engine injects from a bound connection or machine is left out: a util
    declares it only so the sandbox lets it through, and nobody sets it.
    """
    injected = connection_token_vars() | machine_env_vars()
    declarers: dict[str, list[dict]] = {}
    for util in utils:
        for var in util.get("secrets", []):
            if var.upper() not in injected:
                declarers.setdefault(var, []).append(util)
    return [{"key": var, "utils": [u["name"] for u in us], "set": var in provisioned,
             "optional": all(_declares_optional(u, var) for u in us),
             "usage": us[0].get("usage", ""), "doc": us[0].get("doc", "")}
            for var, us in sorted(declarers.items())]


def _declares_optional(util: dict, var: str) -> bool:
    return var.upper() in {name.upper() for name in util.get("optional_secrets", [])}


def _parse_map(raw: str) -> dict | None:
    """The secret value as a JSON object, or None if it isn't one (a scalar secret)."""
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


class SecretBody(BaseModel):
    key: str
    value: str


class SecretEntry(BaseModel):
    name: str
    value: dict


@router.put("/settings/secrets/{key}/entry")
def put_secret_entry(key: str, body: SecretEntry) -> dict:
    """Add or replace one named entry in a JSON-map secret, creating the secret if unset."""
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "an entry name is required")

    def put(raw: str | None) -> str:
        data = _parse_map(raw) if raw else {}
        if data is None:
            raise HTTPException(
                400, f"{key} holds a non-JSON-object value — clear it to use entries")
        data[name] = body.value
        return json.dumps(data, separators=(",", ":"))

    try:
        new = secret_store.update_secret(key.strip(), put)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True, "entries": sorted(_parse_map(new or "") or {})}


@router.delete("/settings/secrets/{key}/entry/{name}")
def delete_secret_entry(key: str, name: str) -> dict:
    """Remove one entry from a JSON-map secret; dropping the last entry deletes the secret."""

    def drop(raw: str | None) -> str | None:
        data = _parse_map(raw or "{}")
        if not data or name not in data:
            raise HTTPException(404, f"no entry {name!r} in {key}")
        del data[name]
        return json.dumps(data, separators=(",", ":")) if data else None

    try:
        new = secret_store.update_secret(key, drop)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True, "entries": sorted(_parse_map(new or "") or {})}


@router.put("/settings/secrets")
def put_secret(body: SecretBody) -> dict:
    try:
        secret_store.set_secret(body.key.strip(), body.value)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(500, f"cannot write the secrets store: {exc}") from exc
    return {"ok": True, "keys": secret_store.secret_keys()}


@router.delete("/settings/secrets/{key}")
def remove_secret(key: str) -> dict:
    if not secret_store.delete_secret(key):
        raise HTTPException(404, f"no secret {key!r}")
    return {"ok": True, "keys": secret_store.secret_keys()}
