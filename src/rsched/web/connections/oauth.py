"""The OAuth consent, from the authorize URL to the stored connection: auth-code, with PKCE where
the provider takes it.

`authorize-start` hands out the provider's URL, the user consents in a browser, and the provider
redirects to the public `/oauth/callback`, which exchanges the code and stores the connection while
the card polls the flow. That callback is the one route here without the bearer dependency, because
a redirect carries no auth header; the flow's unguessable `state` stands in for it.
"""

from __future__ import annotations

import html
import logging
import time
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from rsched.connections import exchange, providers, redirecturi, store
from rsched.connections.store import Connection

from .flows import PendingFlow, PendingFlows

log = logging.getLogger("rsched.connections")

router = APIRouter()            # mounted under /api, behind the bearer
callback_router = APIRouter()   # mounted at the root, UNAUTHENTICATED

pending_flows = PendingFlows()


class AuthorizeStart(BaseModel):
    account: str


@router.post("/settings/oauth/{provider}/authorize-start")
def authorize_start(request: Request, provider: str, body: AuthorizeStart) -> dict:
    """The provider's authorize URL and the id to poll its flow by.

    `caveat` names a redirect target the provider will refuse, which its own error page would not
    explain. It is not a refusal: the card asks before it opens the tab.
    """
    prov = providers.get_provider(provider)
    if prov is None:
        raise HTTPException(404, f"unknown provider {provider!r}")
    account = body.account.strip()
    if not account:
        raise HTTPException(400, "an account label is required")
    if not store.is_label(account):
        raise HTTPException(400, f"account label {account!r} cannot be stored — use lowercase "
                                 "letters, digits, - and _, starting with a letter or a digit")
    creds = providers.client_creds(provider)
    if creds is None:
        cid_key, _ = providers.creds_secret_keys(provider)
        raise HTTPException(400, f"set {cid_key} (and its secret) in Settings → Secrets first")
    flow = PendingFlow(provider=provider, account=account, redirect_uri=_redirect_uri(request))
    params = {"client_id": creds.client_id, "redirect_uri": flow.redirect_uri,
              "response_type": "code", "state": flow.state}
    if prov.uses_pkce:
        params["code_challenge"] = flow.code_challenge
        params["code_challenge_method"] = "S256"
    if prov.scoped:
        scope = providers.authorize_scopes(provider)
        if not scope:
            key = providers.scopes_secret_key(provider)
            raise HTTPException(400, f"set {key} in Settings → Secrets first — {prov.name} "
                                     "requires explicit OAuth scopes (no default is assumed)")
        params["scope"] = scope
    params.update(prov.authorize_extra)
    pending_flows.add(flow)       # only once nothing can refuse it any more
    return {"flow_id": flow.flow_id, "authorize_url": f"{prov.authorize_url}?{urlencode(params)}",
            "caveat": redirecturi.private_host_caveat(flow.redirect_uri)}


@router.get("/settings/oauth/flow/{flow_id}")
def oauth_flow(flow_id: str) -> dict:
    """Where a consent stands: pending | connected | error."""
    flow = pending_flows.get(flow_id)
    if flow is None:
        raise HTTPException(404, "unknown or expired flow — start again")
    return {"status": flow.status, "error": flow.error,
            "provider": flow.provider, "account": flow.account}


@callback_router.get("/oauth/callback")
def oauth_callback(state: str = "", code: str = "", error: str = "") -> HTMLResponse:
    """Where the provider sends the browser back to. Every outcome is a page a person reads, and
    no page or log line carries the code or a token.
    """
    flow = pending_flows.claim(state)
    if flow is None:
        log.warning("oauth callback rejected: unknown or expired state")
        return _page("Connection failed", "This authorization link is unknown or expired.", 400)
    if error:
        pending_flows.settle(flow, "error", error)
        log.warning("oauth callback: provider reported an error for %s", flow.provider)
        # the one text from outside that reaches a page, so the one that is escaped
        return _page("Connection failed",
                     f"The provider reported an error: {html.escape(error[:200])}.", 400)
    if not code:
        pending_flows.settle(flow, "error", "no authorization code returned")
        return _page("Connection failed", "No authorization code was returned.", 400)
    try:
        store.set_connection(_exchange(flow, code))
    except Exception as exc:  # whatever went wrong, the browser needs a page and the card a status
        pending_flows.settle(flow, "error", str(exc))
        log.warning("oauth callback: token exchange failed for %s: %s", flow.provider, exc)
        return _page("Connection failed", "Could not exchange the authorization code.", 502)
    pending_flows.settle(flow, "connected")
    return _page("Connected", f"Your {flow.provider} account is connected.")


def _redirect_uri(request: Request) -> str:
    base = request.app.state.server.public_url.rstrip("/")
    if not base:
        raise HTTPException(400, "set the instance public_url in Settings first — it is the OAuth "
                                 "redirect target: the external https base a browser reaches "
                                 "this instance at")
    return f"{base}/oauth/callback"


def _exchange(flow: PendingFlow, code: str) -> Connection:
    """The connection the provider grants for this code. Raises when it grants none."""
    prov = providers.get_provider(flow.provider)
    creds = providers.client_creds(flow.provider)
    if prov is None or creds is None:
        raise RuntimeError("provider or credentials are no longer configured")
    grant = {"grant_type": "authorization_code", "code": code, "redirect_uri": flow.redirect_uri}
    if prov.uses_pkce:
        grant["code_verifier"] = flow.code_verifier
    resp = exchange.post_token(prov, creds, grant)
    if resp.status_code != 200:
        raise RuntimeError(f"token endpoint returned HTTP {resp.status_code}")
    return _connection_from(flow, prov, resp.json())


def _connection_from(flow: PendingFlow, prov: providers.Provider, payload: dict) -> Connection:
    """The token response as a connection, labelled with the workspace or team it names."""
    access = payload.get("access_token") or ""
    if not access:
        raise RuntimeError("token response carried no access_token")
    now = time.time()
    expires_in = payload.get("expires_in")
    scope = payload.get("scope") or ""
    label = (payload.get("workspace_name")
             or (payload.get("team") or {}).get("name") or flow.account)
    return Connection(provider=flow.provider, account=flow.account, access_token=access,
                      refresh_token=payload.get("refresh_token") or "",
                      expires_at=now + float(expires_in) if prov.expiring and expires_in else 0.0,
                      scopes=scope.split() if isinstance(scope, str) else [str(s) for s in scope],
                      obtained_at=now, label=str(label))


_PAGE = ('<!doctype html><meta charset="utf-8"><title>{title}</title>'
         '<body style="font-family:system-ui;max-width:32rem;margin:4rem auto;text-align:center">'
         "<h2>{title}</h2><p>{body}</p>"
         '<p style="color:#888">You can close this tab and return to Settings.</p></body>')


def _page(title: str, body: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(_PAGE.format(title=title, body=body), status_code=status)
