"""The Connections card: the providers and accounts it lists, and what it saves — the instance's
public URL, a provider's consent scopes, a connection's removal.

Saving scopes changes no token. They are what the NEXT consent asks for, so a provider's row
carries `requested` beside each connection's own granted `scopes`.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from rsched.config.store import update_config
from rsched.connections import providers, scopes, store
from rsched.secrets import store as secret_store

router = APIRouter()


@router.get("/settings/oauth")
def oauth_status(request: Request) -> dict:
    public_url = request.app.state.server.public_url
    return {"public_url": public_url, "public_url_set": bool(public_url),
            "providers": [_provider_row(providers.PROVIDERS[pid])
                          for pid in providers.provider_ids()],
            "connections": store.list_connections()}


class PublicUrl(BaseModel):
    public_url: str


@router.put("/settings/oauth/public-url")
def set_public_url(request: Request, body: PublicUrl) -> dict:
    """Save the external base URL the OAuth redirect target is built on, and apply it live so the
    very next consent uses it.
    """
    url = body.public_url.strip().rstrip("/")
    if url and not url.startswith(("http://", "https://")):
        raise HTTPException(400, "public_url must start with http:// or https://")
    update_config(request.app.state.server, lambda raw: raw.update({"public_url": url}))
    request.app.state.server.public_url = url
    return {"ok": True, "public_url": url}


class ScopeList(BaseModel):
    scopes: list[str] = Field(max_length=200)


@router.put("/settings/oauth/{provider}/scopes")
def put_scopes(provider: str, body: ScopeList) -> dict:
    """Save the whole list the editor shows, as the secret a consent reads its scopes from."""
    if providers.get_provider(provider) is None:
        raise HTTPException(404, f"unknown provider {provider!r}")
    wanted = list(dict.fromkeys(s for s in (scopes.normalize(provider, x) for x in body.scopes)
                                if s))
    errors, warnings = scopes.judge(provider, wanted)
    if errors:
        raise HTTPException(400, "; ".join(errors))
    try:
        secret_store.set_secret(providers.scopes_secret_key(provider), " ".join(wanted))
    except (ValueError, OSError) as exc:
        raise HTTPException(500, f"cannot write the secrets store: {exc}") from exc
    return {"ok": True, "requested": wanted, "warnings": warnings}


@router.delete("/settings/oauth/{provider}/{account}")
def oauth_delete(provider: str, account: str) -> dict:
    if not store.delete_connection(provider, account):
        raise HTTPException(404, f"no connection {provider}:{account}")
    return {"ok": True}


def _provider_row(prov: providers.Provider) -> dict:
    """What the card shows of one provider; a scoped one brings its scope editor's fields."""
    id_key, secret_key = providers.creds_secret_keys(prov.id)
    row = {"id": prov.id, "name": prov.name, "expiring": prov.expiring,
           "configured": providers.client_creds(prov.id) is not None,
           "console_url": prov.console_url,
           "client_id_key": id_key, "client_secret_key": secret_key,
           "scoped": prov.scoped, "scopes_key": providers.scopes_secret_key(prov.id),
           "scopes_set": not prov.scoped or bool(providers.authorize_scopes(prov.id))}
    return {**row, **_scope_fields(prov)} if prov.scoped else row


def _scope_fields(prov: providers.Provider) -> dict:
    """The scope editor's read: the list, its verdicts, and where in the provider's own console
    the scopes are enabled. A known project narrows the row's `console_url` to it.
    """
    requested = scopes.current(prov.id)
    errors, warnings = scopes.judge(prov.id, requested) if requested else ([], [])
    groups = {s: scopes.api_of(s) for s in requested}
    console = scopes.console_links(prov.id, set(groups.values()))
    fields = {"requested": requested,
              "groups": groups,
              "console": console,
              "max_scopes": prov.max_scopes,
              "scope_prefixes": list(prov.scope_prefixes),
              "scope_base": prov.scope_base,
              "scope_docs": scopes.DOCS_URL if prov.scope_base else "",
              "creds_from": prov.creds_from,
              "scope_errors": errors, "scope_warnings": warnings}
    if console and prov.console_url:
        joiner = "&" if "?" in prov.console_url else "?"
        fields["console_url"] = f"{prov.console_url}{joiner}project={console['project']}"
    return fields
