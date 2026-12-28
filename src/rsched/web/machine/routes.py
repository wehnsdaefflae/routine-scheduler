"""`/api/machine`: the machine's state for the console, one screen opened or ended, and power off.

The state is always answered, `unknown` with the reason when the broker is not: an error page would
read as "no machine". An act the broker refuses is an error that carries the broker's own words.
"""

from __future__ import annotations

import asyncio
import re
from typing import Literal, NoReturn

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from . import broker, view

router = APIRouter(tags=["machine"])

Home = Literal["routines", "conversations", "background"]
#: What the broker takes as a directory name.
_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,80}")
#: Refusals that say something about the request; every other failure is the machine's.
_CONFLICTS = {"refused", "busy"}


class PowerOffBody(BaseModel):
    """The users the operator was told are affected, as `needed_by` names them."""

    model_config = ConfigDict(extra="forbid")

    affected: list[str]


def _fail(exc: broker.BrokerError) -> NoReturn:
    raise HTTPException(409 if exc.code in _CONFLICTS else 502, str(exc)) from exc


def _user(home: str, slug: str) -> broker.User:
    if not _SLUG.fullmatch(slug):
        raise HTTPException(400, f"{slug!r} names no user of the machine")
    return broker.User(home, slug)


@router.get("/machine")
async def get_machine(request: Request) -> dict:
    """The machine's state, who needs it, and one row per user. Never starts it."""
    state, error = None, ""
    try:
        state = await broker.ask("state", timeout_s=broker.STATE_TIMEOUT_S)
    except broker.BrokerError as exc:
        error = str(exc)
    return await asyncio.to_thread(view.picture, request.app.state.server, state, error)


@router.post("/machine/power-off")
async def power_off(body: PowerOffBody) -> dict:
    """End everything in the machine now and turn it off. A 409 names whoever began to need it
    after the operator was told who does, so nobody's work ends unannounced.
    """
    try:
        state = await broker.ask("state", timeout_s=broker.STATE_TIMEOUT_S)
        needed = {str(need.get("user")) for need in state.get("needed_by") or []}
        if unnamed := sorted(needed - set(body.affected)):
            raise HTTPException(409, f"{', '.join(unnamed)} began to use the machine meanwhile — "
                                     "look again before powering it off")
        await broker.ask("power_off", timeout_s=broker.POWER_OFF_TIMEOUT_S)
    except broker.BrokerError as exc:
        _fail(exc)
    return {"ok": True}


@router.post("/machine/users/{home}/{slug}/screen/open")
async def open_screen(request: Request, home: Home, slug: str) -> dict:
    """Open a user's screen for the operator. Wakes the machine, and keeps it awake for as long as
    the screen is watched.
    """
    try:
        opened = await request.app.state.machine_viewers.open(_user(home, slug))
    except broker.BrokerError as exc:
        _fail(exc)
    return {"ok": True, **opened}


@router.post("/machine/users/{home}/{slug}/screen/end")
async def end_screen(home: Home, slug: str) -> dict:
    """End one user's screen and what runs on it; its commands go on."""
    try:
        answer = await broker.ask("end_screen", timeout_s=broker.END_TIMEOUT_S,
                                  user=_user(home, slug).wire())
    except broker.BrokerError as exc:
        _fail(exc)
    return {"ok": True, "ended": bool(answer.get("ended"))}
