"""The OAuth token-endpoint POST — the one place a client secret goes on the wire. The connect
callback (authorization_code) and the refresh pass (refresh_token) send different grants in
the same PROVIDER dialect, and that dialect is written once: a quirk known to the connect copy
alone would fail a token lifetime later, at refresh.
"""

from __future__ import annotations

import httpx

from .providers import ClientCreds, Provider


def post_token(prov: Provider, creds: ClientCreds, data: dict[str, str]) -> httpx.Response:
    """POST one grant to `prov`'s token endpoint and return the RAW response.

    `data` carries only the grant-specific fields; the client credentials go on however this
    provider takes them, and a public PKCE client's empty `client_secret` is not sent. The
    response comes back unread because the two callers read a failure differently.
    """
    body = dict(data)          # never mutate the caller's grant dict
    auth: tuple[str, str] | None = None
    if prov.exchange_auth == "basic":
        auth = (creds.client_id, creds.client_secret)
    else:
        body["client_id"] = creds.client_id
        if creds.client_secret:
            body["client_secret"] = creds.client_secret
    headers = {"Accept": "application/json"}
    if prov.exchange_encoding == "json":
        return httpx.post(prov.token_url, json=body, auth=auth, headers=headers, timeout=20)
    return httpx.post(prov.token_url, data=body, auth=auth, headers=headers, timeout=20)
