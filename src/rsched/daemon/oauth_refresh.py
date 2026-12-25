"""Keeps every expiring OAuth connection's access token valid, so a run always reads a live one.

A provider that refuses the grant flags the connection `needs_reauth`, which Settings → Connections
shows; a provider that is down or rate-limiting is asked again next tick. A store write goes through
only while the record still holds the refresh token this pass used: a person who re-authorized
meanwhile has the fresher grant.
"""

from __future__ import annotations

import asyncio
import logging
import time

import httpx

from rsched.config import ServerConfig
from rsched.connections import exchange, providers, store
from rsched.connections.providers import Provider
from rsched.connections.store import Connection

from .tickguard import ItemGuard, PassGuard

log = logging.getLogger("rsched.connections.refresh")

#: How long before its expiry a token is refreshed.
REFRESH_MARGIN_S = 300

#: The lifetime assumed when a response names none: recorded as unknown, the token would read as due
#: on every tick.
DEFAULT_TOKEN_LIFETIME_S = 3600.0

#: The statuses by which a provider refuses the grant itself (RFC 6749 §5.2; some answer 403). Any
#: other failure is transient: a flagged connection is withheld from every run until a person
#: re-authorizes it, too high a price for an outage.
REFUSED = frozenset({400, 401, 403})


class OAuthRefreshManager:
    """Started by every scheduler tick and run beside it, one pass at a time: a provider that is
    down takes its full timeout, which awaited inside the tick would hold every fire.
    """

    def __init__(self, server: ServerConfig) -> None:
        self.server = server
        self.guard = ItemGuard(server.routines_home, "oauth refresh manager")
        self.pass_guard = PassGuard(server.routines_home, "oauth refresh manager")

    async def tick(self) -> None:
        """One refresh pass, in a worker thread. Never raises: a failing connection is filed under
        its key, and a pass that dies before reaching one under the manager's name.
        """
        with self.pass_guard.tick():
            await asyncio.to_thread(self._refresh_due, time.time())

    def _refresh_due(self, now: float) -> None:
        for conn in store.load_connections().values():
            prov = providers.get_provider(conn.provider)
            if prov is None or not prov.expiring or not conn.refresh_token or conn.needs_reauth:
                continue
            # 0 means the expiry is unknown, so it is refreshed too
            if conn.expires_at and conn.expires_at - now > REFRESH_MARGIN_S:
                continue
            with self.guard.item(conn.key()):   # one bad connection never starves the rest
                self._refresh_one(conn, prov)

    def _refresh_one(self, conn: Connection, prov: Provider) -> None:
        creds = providers.client_creds(conn.provider)
        if creds is None:
            log.warning("oauth refresh: no client creds for %s — skipping", conn.provider)
            return
        data = {"grant_type": "refresh_token", "refresh_token": conn.refresh_token}
        try:
            resp = exchange.post_token(prov, creds, data)
        except httpx.HTTPError as exc:
            log.warning("oauth refresh: network error for %s: %s", conn.key(), exc)
            return
        if resp.status_code in REFUSED:
            self._mark_reauth(conn, f"refresh HTTP {resp.status_code}")
            return
        if resp.status_code != 200:
            log.warning("oauth refresh: %s answered HTTP %s — retrying next tick",
                        conn.key(), resp.status_code)
            return
        try:
            payload = resp.json()
        except ValueError:
            # an anomaly of the provider, not a dead grant
            log.warning("oauth refresh: %s returned unparseable JSON — retrying later",
                        conn.key())
            return
        access = payload.get("access_token")
        if not access:
            self._mark_reauth(conn, "refresh returned no access_token")
            return
        expires_in = payload.get("expires_in")
        old_refresh = conn.refresh_token

        def apply(cur: Connection | None) -> Connection | None:
            if cur is None or cur.refresh_token != old_refresh:
                return None   # re-authorized during the exchange: that record is fresher
            cur.access_token = access
            if payload.get("refresh_token"):    # the provider rotates it
                cur.refresh_token = payload["refresh_token"]
            cur.expires_at = time.time() + (float(expires_in) if expires_in
                                            else DEFAULT_TOKEN_LIFETIME_S)
            cur.needs_reauth = False
            return cur

        if store.update_connection(conn.provider, conn.account, apply):
            log.info("oauth refresh: renewed %s", conn.key())
        else:
            log.info("oauth refresh: %s changed during the exchange — kept the newer record",
                     conn.key())

    def _mark_reauth(self, conn: Connection, why: str) -> None:
        def apply(cur: Connection | None) -> Connection | None:
            if cur is None or cur.refresh_token != conn.refresh_token:
                return None   # re-authorized meanwhile — nothing to flag
            cur.needs_reauth = True
            return cur

        if not store.update_connection(conn.provider, conn.account, apply):
            return
        log.warning("oauth refresh: %s needs re-auth (%s)", conn.key(), why)
