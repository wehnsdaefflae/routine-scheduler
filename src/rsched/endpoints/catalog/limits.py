"""A model's limits as its ROUTE publishes them — discovered, cached, never hand-entered.

A figure belongs to the route a call takes, not to the model's name: an endpoint behind a
gateway is sized by the route each name resolves to (`routes`), any other by its own listing
(`providers`), Anthropic's own API by the static window table. Nothing falls back to a public
figure: a route that publishes nothing stays UNKNOWN. The cache is derived state,
`.control/model-limits.json`; a refresh re-asks, resolution only ever READS it.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from rsched.core.paths import atomic_write_json, expand, read_json

from . import prices, providers, routes
from .providers import Figures

if TYPE_CHECKING:
    from rsched.config import EndpointConfig, GatewayConfig, ServerConfig

log = logging.getLogger("rsched.limits")

LIMITS_FILE = Path(".control") / "model-limits.json"
#: How long a discovered figure is trusted before the daemon re-asks. An edited gateway routing
#: file makes the cache stale at once (`_routes_changed`).
TTL = timedelta(hours=24)

#: Claude WINDOWS on ANTHROPIC'S OWN API — a direct `kind: anthropic` endpoint, or a gateway's
#: `anthropic` route — whose listing needs a key only the gateway holds. Never a proxy's figure.
#: Shown in Settings as `source: table`; it carries no output maxima.
STATIC_WINDOWS: dict[str, int] = {
    # https://platform.claude.com/docs/en/about-claude/models/overview. A key matches every id
    # that STARTS with it (dated snapshots, 5-series point revisions); the 4-series changed
    # window between revisions, so each is keyed on its own. Retired models are not listed.
    "claude-opus-4-6": 1_000_000, "claude-opus-4-7": 1_000_000,
    "claude-opus-4-8": 1_000_000, "claude-opus-5": 1_000_000,
    "claude-sonnet-4-6": 1_000_000, "claude-sonnet-5": 1_000_000,
    "claude-fable-5": 1_000_000, "claude-mythos-5": 1_000_000,
    "claude-haiku-5": 1_000_000,
    "claude-opus-4-5": 200_000, "claude-sonnet-4-5": 200_000, "claude-haiku-4-5": 200_000,
}

#: Cache key holding `{endpoint: [served ids]}`. Not a model row — see `_rows`.
SERVED_KEY = "served"


def cache_path(routines_home: Path) -> Path:
    return routines_home / LIMITS_FILE


def _key(endpoint: str, model: str) -> str:
    """One model row's cache key."""
    return f"{endpoint}|{model}"


def load(routines_home: Path) -> dict:
    """The whole cache: model rows by `_key`, plus `fetched`, `checked_models` and `served`."""
    data = read_json(cache_path(routines_home))
    return data if isinstance(data, dict) else {}


def lookup(routines_home: Path, endpoint: str, model: str) -> dict | None:
    """The discovered limits row for one (endpoint, model), or None. Never fetches: this sits
    on the per-turn resolution path.
    """
    row = load(routines_home).get(_key(endpoint, model))
    return row if isinstance(row, dict) and row.get("context_tokens") else None


def _rows(cache: dict) -> dict:
    """The model rows alone: every count of "how many models do we know" means these."""
    return {k: v for k, v in cache.items()
            if "|" in k and isinstance(v, dict)}


def serves(routines_home: Path, endpoint: str, model: str) -> bool | None:
    """Whether the endpoint's provider LISTS this model id. None when it publishes no listing
    or was unreachable at the last refresh — unanswered, which must not be reported as a no.
    """
    served = load(routines_home).get(SERVED_KEY)
    ids = served.get(endpoint) if isinstance(served, dict) else None
    return model in ids if isinstance(ids, list) else None


def window_tokens(row: dict) -> int:
    """A limits row's context window in tokens, or 0 when it carries none."""
    ctx = row.get("context_tokens")
    return int(ctx) if isinstance(ctx, int | float) and ctx > 0 else 0


def _static_window(model_id: str) -> int | None:
    low = model_id.lower()
    for prefix, window in STATIC_WINDOWS.items():
        if low.startswith(prefix) or f"/{prefix}" in low:
            return window
    return None


def _figures(table: dict[str, Figures], mid: str, provider: str, route: routes.Route | None,
             sources: routes.Sources) -> tuple[Figures | None, str]:
    """`(figures, source)` for one model: the route's catalog behind a gateway, else what the
    endpoint's own provider published, else — on Anthropic's own API alone — the static table.
    """
    if route is not None:
        return sources.route(route), ("table" if route.catalog == "anthropic" else route.catalog)
    if hit := table.get(mid):
        return hit, provider
    if provider == "table" and (static := _static_window(mid)) is not None:
        return (static, None), "table"
    return None, provider


def _row(figures: Figures, name: str, source: str, route: routes.Route | None,
         sources: routes.Sources, now: datetime) -> dict:
    """One cache row: the window and the published output maximum, adopted verbatim — except a
    placeholder (`routes.is_placeholder`), which is replaced by a real maximum or left unknown.
    """
    ctx, published = figures
    out = sources.output_for(name) if routes.is_placeholder(figures) else published
    return {"context_tokens": ctx, "max_output_tokens": out,
            "provider_max_output_tokens": published, "source": source,
            "route": route.label() if route is not None else None, "fetched": now.isoformat()}


class _Refresh:
    """One refresh's working state: the catalogs read so far, each gateway's routing document,
    and the cache being written.
    """

    def __init__(self, server: ServerConfig, cache: dict, now: datetime) -> None:
        self.server, self.cache, self.now = server, cache, now
        self.sources = routes.Sources(anthropic=_static_window)
        self.docs: dict[str, dict | None] = {}
        self.out: dict = {"fetched": now.isoformat(), "checked_models": [
            _key(mc.endpoint, mc.model) for mc in server.models.values()]}
        self.misses: list[str] = []
        cached_served = cache.get(SERVED_KEY)
        self.prev_served: dict = cached_served if isinstance(cached_served, dict) else {}
        self.served_out: dict[str, list[str]] = {}

    def _gateway(self, ep: EndpointConfig) -> tuple[GatewayConfig | None, dict | None]:
        """The endpoint's gateway and its routing document, or `(None, None)` without one."""
        gateway = (self.server.gateways or {}).get(ep.gateway) if ep.gateway else None
        if gateway is None:
            return None, None
        if gateway.name not in self.docs:
            self.docs[gateway.name] = routes.load(gateway)
        return gateway, self.docs[gateway.name]

    def endpoint(self, ep_name: str, ep: EndpointConfig, model_ids: list[str]) -> None:
        """Read one endpoint's listing and write a row for each of its configured models."""
        provider = providers.provider_of(ep)
        try:
            table, served = providers.read(provider, ep)
        except Exception as exc:
            log.warning("limits: %s discovery failed: %s", ep_name, exc)
            table, served = {}, None
        # an UNANSWERED listing keeps the previous set — a down provider is not "not served"
        if served:
            self.served_out[ep_name] = sorted(served)
        elif kept := self.prev_served.get(ep_name):
            self.served_out[ep_name] = kept
        gateway, doc = self._gateway(ep)
        for mid in model_ids:
            route = (routes.resolve(gateway, doc, mid)
                     if gateway is not None and doc is not None else None)
            hit: Figures | None = None
            source = provider
            # behind a gateway only a resolved route sizes a name, never the gateway's listing
            if gateway is None or route is not None:
                hit, source = _figures(table, mid, provider, route, self.sources)
            if hit is None:
                self.misses.append(f"{ep_name}/{mid}")
                # one bad fetch must not forget a figure that is still true
                if prev := self.cache.get(_key(ep_name, mid)):
                    self.out[_key(ep_name, mid)] = prev
                continue
            name = route.catalog_id() if route is not None else mid
            self.out[_key(ep_name, mid)] = _row(hit, name, source, route, self.sources, self.now)


def refresh(server: ServerConfig, *, force: bool = False) -> dict:
    """Re-ask every configured provider and rewrite the cache, unless it is fresh and not
    `force`d. Returns `{written, skipped, misses}`. A provider fault never raises: one that is
    down leaves the previous figures in place. The prices ride the same read of the reference
    catalog.
    """
    home = server.routines_home
    cache = load(home)
    if not force and not stale(server):
        return {"written": 0, "skipped": len(_rows(cache)), "misses": []}

    by_endpoint: dict[str, list[str]] = {}
    for mc in server.models.values():
        by_endpoint.setdefault(mc.endpoint, []).append(mc.model)
    run = _Refresh(server, cache, datetime.now(UTC))
    for ep_name, model_ids in sorted(by_endpoint.items()):
        if (ep := server.endpoints.get(ep_name)) is not None:
            run.endpoint(ep_name, ep, model_ids)
    out = run.out
    if run.served_out:
        out[SERVED_KEY] = run.served_out
    try:
        prices.refresh(server, run.sources.openrouter_body())
    except Exception as exc:
        log.warning("limits: price refresh failed: %s", exc)
    cache_path(home).parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(cache_path(home), out)
    if run.misses:
        log.info("limits: %d model(s) without route figures: %s",
                 len(run.misses), ", ".join(run.misses))
    return {"written": len(_rows(out)), "skipped": 0, "misses": run.misses}


def stale(server: ServerConfig) -> bool:
    """Whether a refresh is due: the cache is absent or older than the TTL, a configured model
    was never checked or never priced, or a gateway's routing changed since.
    """
    cache = load(server.routines_home)
    if _missing_models(server, cache) or prices.missing(server):
        return True
    fetched = cache.get("fetched")
    if not fetched:
        return True
    try:
        at = datetime.fromisoformat(str(fetched))
    except ValueError:
        return True
    return at + TTL <= datetime.now(UTC) or _routes_changed(server, at)


def _routes_changed(server: ServerConfig, since: datetime) -> bool:
    """A gateway routing file modified after `since` — an alias may now name another route."""
    for gateway in (server.gateways or {}).values():
        try:
            mtime = expand(gateway.routes_file).stat().st_mtime if gateway.routes_file else 0.0
        except OSError:
            continue
        if mtime and datetime.fromtimestamp(mtime, UTC) > since:
            return True
    return False


def _missing_models(server: ServerConfig, cache: dict) -> bool:
    """Whether a configured model was never checked: a fresh timestamp must not hide a newly
    added one.
    """
    checked = cache.get("checked_models", cache)
    return any(_key(mc.endpoint, mc.model) not in checked for mc in server.models.values())
