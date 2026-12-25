"""The routes about the instance itself rather than one routine: its status and first run, the
global live stream, push, desktops, stored credentials, the directory picker and the daemon's own
stacks. One router per concern, assembled here into the single authenticated router the app mounts;
the console's root files and the event socket carry no bearer and are mounted apart
(`console.router`, `events.ws_router`).
"""

from __future__ import annotations

from fastapi import APIRouter

from . import console, credentials, debug, desktops, events, fs, push, status

__all__ = ["console", "events", "router"]

router = APIRouter()
for _mod in (status, events, push, desktops, credentials, fs, debug):
    router.include_router(_mod.router)
