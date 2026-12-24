"""Refresh expiring OAuth access tokens on the scheduler tick.

The daemon/web process is the single writer of the connection store; this manager keeps each
EXPIRING-provider connection's access token valid (refreshing ~5 min before expiry) and persists
any ROTATED refresh_token, so a run always reads a live token from disk. Non-expiring providers
(Notion — long-lived bearer, no refresh_token) are skipped, so an instance that only uses those
never does any work here. A refresh that the provider REFUSES (`REFUSED`) flags the connection
`needs_reauth`, which badges it in Settings → Connections — the console record IS the
notification; a provider that is down or rate-limiting is retried next tick instead.

A refresh that RAISES (an unreadable store record, a provider client that throws, a bug here) is
contained per connection by `tickguard.ItemGuard`, like the trigger, one-shot and lane-run
managers: the rest of the pass still gets its turn, the traceback goes to the daemon log on every
pass, and `scheduler_tick_error` is filed ONCE — naming the connection key — until that connection
next refreshes successfully. Before that, the loop swallowed the exception into a log line and put
nothing on any surface, so a connection failing every pass was invisible.

The token POST is `oauth/exchange.post_token` — the same blocking httpx call the connect flow
makes, so a provider's client-auth style and body encoding are honoured identically here and
at connect. The async `tick` runs it in a worker thread so it never blocks the scheduler loop.
Store writes are serialized by the store's own lock, so the worker thread and the web callback
can't clobber each other.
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

REFRESH_MARGIN_S = 300   # refresh once a token is within 5 minutes of expiry
# A refresh response that reports no expires_in gets this assumed lifetime — writing
# expires_at=0 instead made "unknown" look permanently due and hammered the provider
# every 5-second tick.
DEFAULT_TOKEN_LIFETIME_S = 3600.0
# The statuses that mean the provider REFUSED the grant (RFC 6749 §5.2: 400 for invalid_grant
# and the other error codes, 401 for invalid_client; some providers answer 403). Only these
# flag `needs_reauth`: a flagged connection is skipped by every later pass and withheld from
# every run, so a 5xx/429/408 flagged with them cost a re-authorization by hand for a provider
# outage. Every other non-200 is transient, like a network error.
REFUSED = frozenset({400, 401, 403})


class OAuthRefreshManager:
    """Started by every scheduler tick and run BESIDE it (`Scheduler._off_tick`), one pass at a
    time: a pass POSTs to each due provider with a 20 s timeout, and a provider that is down
    keeps every connection due — awaited inside the tick, it held every fire behind it.
    """

    def __init__(self, server: ServerConfig):
        self.server = server
        self.guard = ItemGuard(server.routines_home, "oauth refresh manager")
        self.pass_guard = PassGuard(server.routines_home, "oauth refresh manager")

    async def tick(self) -> None:
        """One refresh pass, off the event loop. Never raises into the scheduler.

        A failure before any connection is reached — an unreadable connection store, a
        provider lookup that throws — is filed by the pass guard rather than logged where
        nobody reads it.
        """
        with self.pass_guard.tick():
            await asyncio.to_thread(self._refresh_due, time.time())

    def _refresh_due(self, now: float) -> None:
        for conn in store.load_connections().values():
            prov = providers.get_provider(conn.provider)
            if prov is None or not prov.expiring or not conn.refresh_token or conn.needs_reauth:
                continue
            # expires_at == 0 means "unknown/never" — refresh it too, defensively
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
            return   # transient — try again next tick, don't flag needs_reauth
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
            # a 200 with a garbled body is a provider anomaly, not a dead grant —
            # transient like a network error; try again next tick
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
            # Compare-and-swap on the refresh token: if the record changed while our
            # exchange was in flight (the user re-authorized in Settings), the CURRENT
            # record is fresher — writing our result would clobber the new grant.
            if cur is None or cur.refresh_token != old_refresh:
                return None
            cur.access_token = access
            if payload.get("refresh_token"):    # rotation: persist the NEW refresh token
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
        # The web record IS the notification: Settings → Connections badges the connection
        # and the reauth ask reaches the operator there. No implicit outbound send exists.
