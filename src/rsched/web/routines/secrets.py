"""A routine's or a conversation's OWN secrets: the write surface of its per-slug store
(`rsched/secrets/store.py`). One router serves both homes, because the store is keyed by the
run's slug.

An own secret needs no grant — ownership is the grant — and is invisible to every other routine.
Values are write-only and names are the operator's alone (`app.ROUTINE_TOKEN_DENIED_READS`). Each
home resolves the slug through its own registry first, so a typo cannot create an orphan file of
credentials.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from rsched.secrets import store as secret_store
from rsched.web.conversations.conversations_common import conversation_info

from .lookup import routine_info

router = APIRouter(tags=["secrets"])


class ScopedSecretBody(BaseModel):
    key: str
    value: str


def _names(slug: str) -> dict:
    """The slug's own secret NAMES, and which of them shadow a central one — said outright,
    because an own value silently overrides the shared one.
    """
    own = secret_store.routine_secret_keys(slug)
    central = set(secret_store.load_secrets())
    return {"slug": slug, "keys": own,
            "shadowing": sorted(set(own) & central),
            "path": str(secret_store.scoped_path(slug))}


def _put(slug: str, body: ScopedSecretBody, home: str) -> dict:
    try:
        secret_store.set_routine_secret(slug, body.key.strip(), body.value)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(500, f"cannot write the {home}'s secrets store: {exc}") from exc
    return {"ok": True, "keys": secret_store.routine_secret_keys(slug)}


def _delete(slug: str, key: str) -> dict:
    if not secret_store.delete_routine_secret(slug, key):
        raise HTTPException(404, f"{slug} has no own secret {key!r}")
    return {"ok": True, "keys": secret_store.routine_secret_keys(slug)}


@router.get("/routines/{slug}/secrets")
def list_routine_secrets(request: Request, slug: str) -> dict:
    return _names(routine_info(request, slug).slug)


@router.put("/routines/{slug}/secrets")
def put_routine_secret(request: Request, slug: str, body: ScopedSecretBody) -> dict:
    return _put(routine_info(request, slug).slug, body, "routine")


@router.delete("/routines/{slug}/secrets/{key}")
def remove_routine_secret(request: Request, slug: str, key: str) -> dict:
    return _delete(routine_info(request, slug).slug, key)


@router.get("/conversations/{slug}/secrets")
def list_conversation_secrets(request: Request, slug: str) -> dict:
    return _names(conversation_info(request, slug).slug)


@router.put("/conversations/{slug}/secrets")
def put_conversation_secret(request: Request, slug: str, body: ScopedSecretBody) -> dict:
    return _put(conversation_info(request, slug).slug, body, "conversation")


@router.delete("/conversations/{slug}/secrets/{key}")
def remove_conversation_secret(request: Request, slug: str, key: str) -> dict:
    return _delete(conversation_info(request, slug).slug, key)
