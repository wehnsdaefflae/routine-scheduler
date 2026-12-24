"""Where a gateway sends a model NAME, and the limits that ROUTE publishes.

A gateway serves normalised names; its routing file decides which provider answers each one. The
window and output maximum belong to that route, never to the model's public figure — a
subscription login may serve a far smaller window than the API. A name with no single route, a
route whose catalog cannot be read, or plan groups that disagree stay UNKNOWN. Read at a
refresh, never per turn.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

import yaml

from rsched.core.paths import expand, read_yaml

from . import providers
from .providers import Figures

if TYPE_CHECKING:
    from rsched.config import GatewayConfig

log = logging.getLogger("rsched.limits")

#: The catalog that publishes a route's figures: CLIProxyAPI's by plan group, OpenRouter's and
#: Nano-GPT's by exact id, the static window table for Anthropic's own API — or "" for a
#: provider that publishes nothing readable.
Catalog = Literal["cliproxy", "openrouter", "nanogpt", "anthropic", ""]

#: CLIProxyAPI pins a reasoning level in the id it is SENT (`gpt-6.2-sol(max)`); its catalog
#: lists the model once, without the pin.
_LEVEL_PIN = re.compile(r"\([a-z]+\)$")
#: OpenRouter fills `max_completion_tokens` with ⌊0.9 × context_length⌋ when it does not carry a
#: model's real output maximum; one token of slack covers the rounding.
_PLACEHOLDER_SHARE = 0.9
_PLACEHOLDER_SLACK = 1


@dataclass(frozen=True)
class Route:
    """One resolved route: the gateway provider, the id that provider is sent, the catalog
    publishing its figures and, for a CLIProxyAPI login, the plan groups it signs in with.
    """

    provider: str
    upstream: str
    catalog: Catalog
    plans: tuple[str, ...] = ()

    def label(self) -> str:
        plans = f" [{', '.join(self.plans)}]" if self.plans else ""
        return f"{self.provider}:{self.upstream}{plans}"

    def catalog_id(self) -> str:
        """The id the route's catalog lists it under (a CLIProxyAPI level pin removed)."""
        return _LEVEL_PIN.sub("", self.upstream)


def load(gateway: GatewayConfig) -> dict | None:
    """The gateway's routing document (`aliases:` and `providers:`), or None when it cannot be
    read — unanswered, so a refresh keeps what it knew rather than forgetting every route.
    """
    if not gateway.routes_file:
        return None
    try:
        doc = read_yaml(expand(gateway.routes_file), {})
    except (OSError, yaml.YAMLError) as exc:
        log.warning("limits: gateway %s routes unreadable (%s)", gateway.name, exc)
        return None
    return doc if isinstance(doc, dict) else None


def resolve(gateway: GatewayConfig, doc: dict, model_id: str) -> Route | None:
    """The route `model_id` takes through `gateway`, or None when no single route is named: an
    alias names `<provider>:<upstream id>`, an id that is already such a selector routes
    itself, and a routing POLICY name (possibly several models in turn) resolves to nothing.
    """
    providers_doc = doc.get("providers") or {}
    aliases = doc.get("aliases") or {}
    target = aliases.get(model_id) if isinstance(aliases, dict) else None
    if not isinstance(target, str):
        target = model_id
    provider, sep, upstream = target.partition(":")
    if not sep or not isinstance(providers_doc, dict) or provider not in providers_doc:
        return None
    entry = providers_doc.get(provider)
    plans = tuple((gateway.plans or {}).get(provider) or ())
    return Route(provider=provider, upstream=upstream,
                 catalog=catalog_of(provider, entry if isinstance(entry, dict) else {}, plans),
                 plans=plans)


def catalog_of(provider: str, entry: dict, plans: tuple[str, ...]) -> Catalog:
    """Which catalog carries this gateway provider's figures. A provider the operator gave plan
    groups is a CLIProxyAPI login — only the operator knows that, and which plan. The rest are
    recognised as the gateway recognises them: by type name (`provider_type`, else the
    provider's own name) and, for an OpenAI-shaped one, by host.
    """
    if plans:
        return "cliproxy"
    kind = str(entry.get("provider_type") or provider).lower()
    base = str(entry.get("api_base") or "").lower()
    if "openrouter" in base or (kind == "openrouter" and not base):
        return "openrouter"
    if "nano-gpt.com" in base:
        return "nanogpt"
    if kind == "anthropic" and (not base or "api.anthropic.com" in base):
        return "anthropic"
    return ""


def is_placeholder(figures: Figures) -> bool:
    """Whether a published output maximum is the WINDOW restated rather than a cap a request
    can ask for: the 0.9 placeholder, or a figure as large as the window itself. Providers
    validate `input + requested_output <= window`, so asking for either leaves the prompt
    nothing.
    """
    ctx, out = figures
    return out is not None and (out >= ctx
                                or abs(out - _PLACEHOLDER_SHARE * ctx) <= _PLACEHOLDER_SLACK)


class Sources:
    """The catalogs one refresh may consult, each fetched on first use and kept for the rest of
    it. `anthropic` is the static window table `limits` hands in.
    """

    def __init__(self, anthropic: Callable[[str], int | None]) -> None:
        self._anthropic = anthropic
        self._openrouter: dict | None = None
        self._cliproxy: dict | None = None
        self._nanogpt: dict[str, Figures] | None = None

    def openrouter_body(self) -> dict:
        """OpenRouter's whole listing ({} when unreachable) — also the price source."""
        if self._openrouter is None:
            self._openrouter = providers.fetch_reference() or {}
        return self._openrouter

    def _cliproxy_groups(self) -> dict:
        if self._cliproxy is None:
            self._cliproxy = providers.cliproxy_groups()
        return self._cliproxy

    def _nanogpt_figures(self) -> dict[str, Figures]:
        if self._nanogpt is None:
            self._nanogpt = providers.nanogpt_detailed()[0]
        return self._nanogpt

    def _openrouter_figures(self, model_id: str) -> Figures | None:
        for row in self.openrouter_body().get("data") or []:
            if isinstance(row, dict) and row.get("id") == model_id:
                return providers.openrouter_figures(row)
        return None

    def _cliproxy_figures(self, model_id: str, plans: tuple[str, ...]) -> Figures | None:
        """The id's figures in the given plan groups. Two plans listing it with DIFFERENT
        figures leave it unknown: which login serves the call is the proxy's choice.
        """
        groups = self._cliproxy_groups()
        found = {fig for plan in plans for row in groups.get(plan) or []
                 if isinstance(row, dict) and row.get("id") == model_id
                 and (fig := providers.cliproxy_figures(row))}
        if len(found) > 1:
            log.info("limits: %s differs between plans %s — left unknown", model_id, plans)
        return found.pop() if len(found) == 1 else None

    def route(self, route: Route) -> Figures | None:
        """The figures `route` publishes in its own catalog, or None when it publishes none."""
        mid = route.catalog_id()
        if route.catalog == "cliproxy":
            return self._cliproxy_figures(mid, route.plans)
        if route.catalog == "openrouter":
            return self._openrouter_figures(mid)
        if route.catalog == "nanogpt":
            return self._nanogpt_figures().get(mid)
        if route.catalog == "anthropic":
            window = self._anthropic(mid)
            return (window, None) if window else None
        return None

    def output_for(self, model_id: str) -> int | None:
        """A REAL output maximum for a model whose route published a placeholder: the one
        figure Nano-GPT's listing and every CLIProxyAPI plan agree on under the name vendors
        share (`providers.reference_name`), placeholders excluded. Sources that disagree, or
        none at all, leave it unknown.
        """
        name = providers.reference_name(model_id)
        rows = [fig for mid, fig in self._nanogpt_figures().items()
                if providers.reference_name(mid) == name]
        rows += [fig for group in self._cliproxy_groups().values() if isinstance(group, list)
                 for row in group if isinstance(row, dict)
                 and providers.reference_name(str(row.get("id", ""))) == name
                 and (fig := providers.cliproxy_figures(row))]
        outs = {out for fig in rows if not is_placeholder(fig) and (out := fig[1])}
        return outs.pop() if len(outs) == 1 else None
