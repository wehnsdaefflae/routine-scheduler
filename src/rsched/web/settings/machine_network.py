"""The page of the machine's network rule: the rule as saved, also one that cannot be read, a draft
judged as it is typed, and the save. The rule itself is `machine_network` in config.yaml; what the
operator noted beside an entry is kept apart, because nothing but this page reads it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from rsched.config import ServerConfig
from rsched.config.machine_network import MachineNetwork, NetworkMode, read_rule
from rsched.core.paths import atomic_write_json, read_json, read_yaml

from .machine_reach import as_rows, judge, model_gateways, reach
from .virtual_machine import store

router = APIRouter()

NOTES = Path(".control") / "machine-network-notes.json"


class Draft(BaseModel):
    """A rule being written; the mode is "" until the operator has chosen one."""

    model_config = ConfigDict(extra="forbid")

    mode: NetworkMode | Literal[""]
    entries: list[str] = Field(max_length=1000)


class NotedEntry(BaseModel):
    """One row to save."""

    model_config = ConfigDict(extra="forbid")

    entry: str
    note: str = Field("", max_length=300)


class RuleBody(BaseModel):
    """The whole rule to save: a list is never read under a mode it was not written for."""

    model_config = ConfigDict(extra="forbid")

    mode: NetworkMode
    entries: list[NotedEntry] = Field(max_length=1000)


def _notes(server: ServerConfig) -> dict[str, str]:
    """What is noted beside each entry. A damaged file costs the notes, never the rule."""
    try:
        raw = read_json(server.routines_home / NOTES, {})
    except (OSError, ValueError):
        return {}
    return {str(k): str(v) for k, v in raw.items()} if isinstance(raw, dict) else {}


def _stored(server: ServerConfig) -> tuple[NetworkMode | Literal[""], list[str], str]:
    """(mode, entries, problem) of the rule in effect. One that cannot be read is served as far as
    the file spells it, with what is wrong, so that it is corrected rather than written anew.
    """
    if server.machine_network is not None:
        return server.machine_network.mode, server.machine_network.entries, ""
    raw = (read_yaml(server.source, {}) or {}).get("machine_network") if server.source else None
    problem = "; ".join(read_rule(raw)[1]) or "the rule was changed in the file; reload the config"
    if not isinstance(raw, dict):
        return "", [], problem
    entries = raw.get("entries")
    mode = raw.get("mode")
    return (mode if mode in ("allow", "block") else "",
            [str(entry) for entry in entries] if isinstance(entries, list) else [], problem)


def _judged(server: ServerConfig, mode: NetworkMode | Literal[""], entries: list[str]) -> dict:
    """A rule's rows and, once it could be saved, what it lets a routine reach."""
    rows = judge(entries)
    usable = bool(mode) and all(row.entry for row in rows)
    return {"mode": mode, "entries": as_rows(rows, _notes(server)), "ok": usable,
            "reach": reach(mode, [row.entry for row in rows], model_gateways(server.endpoints))
            if mode and usable else None}


def _answer(server: ServerConfig) -> dict:
    mode, entries, problem = _stored(server)
    return {**_judged(server, mode, entries), "problem": problem,
            "gateways": model_gateways(server.endpoints)}


@router.get("/settings/machine/network")
def get_network(request: Request) -> dict:
    """The rule in effect. `problem` is set when it cannot be read, and then nothing runs in the
    machine.
    """
    return _answer(request.app.state.server)


@router.post("/settings/machine/network/check")
def check_network(request: Request, body: Draft) -> dict:
    """What a draft means. Saves nothing."""
    return _judged(request.app.state.server, body.mode, body.entries)


@router.put("/settings/machine/network")
def set_network(request: Request, body: RuleBody) -> dict:
    """Save the rule, all of it or none; a 400 names every entry that is wrong."""
    server = request.app.state.server
    rows = judge(row.entry for row in body.entries)
    if wrong := [row.why for row in rows if row.why]:
        raise HTTPException(400, "; ".join(wrong))
    rule = MachineNetwork(mode=body.mode, entries=[row.entry for row in rows])
    store(server, {"machine_network": rule.model_dump(mode="json")})
    noted = {row.entry: sent.note.strip() for row, sent in zip(rows, body.entries, strict=True)
             if sent.note.strip()}
    atomic_write_json(server.routines_home / NOTES, noted)
    return {"ok": True, **_answer(server)}
