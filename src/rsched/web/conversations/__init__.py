"""The conversations API, one router per concern, assembled into the single router the app
mounts.
"""

from __future__ import annotations

from fastapi import APIRouter

from . import (
    background,
    branches,
    config,
    create,
    grants,
    messages,
    pages,
    playbooks,
    refusal_flag,
)

router = APIRouter()
# `create` first: its `/conversations/defaults` must match ahead of `/conversations/{slug}`
for _mod in (create, pages, messages, config, playbooks, grants, background, branches,
             refusal_flag):
    router.include_router(_mod.router)
