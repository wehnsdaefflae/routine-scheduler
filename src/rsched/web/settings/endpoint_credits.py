"""An endpoint's account balance, for the providers that publish one (OpenRouter, Nano-GPT).

Provider trouble is an answer, never a failure: the card shows the error text and the link to
the provider's own balance page.
"""

from __future__ import annotations

import asyncio
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Request

from rsched.config import EndpointConfig
from rsched.endpoints.base import EndpointError
from rsched.endpoints.catalog import providers
from rsched.endpoints.credentials import resolve_api_key

from .checks import found

router = APIRouter()

#: The providers with a balance API, each with the page its account is topped up on.
CREDIT_MANAGE_URLS = {
    "openrouter": "https://openrouter.ai/settings/credits",
    "nanogpt": "https://nano-gpt.com/balance",
}
_TIMEOUT_S = 15


def credits_provider(ep: EndpointConfig) -> str | None:
    """Which balance API an endpoint's provider speaks, or None when it has none."""
    provider = providers.provider_of(ep) if ep.kind == "openai" else ""
    return provider if provider in CREDIT_MANAGE_URLS else None


def nanogpt_balance_url(base_url: str) -> str:
    """Nano-GPT's check-balance is on the ORIGIN, beside the OpenAI-compatible /api/v1 the
    endpoint is configured with, not under it.
    """
    parts = urlsplit(base_url)
    return f"{parts.scheme}://{parts.netloc}/api/check-balance"


@router.get("/settings/endpoints/{name}/credits")
async def endpoint_credits(request: Request, name: str) -> dict:
    """What is left on the account, in dollars, plus purchased and used where reported."""
    ep = found(request.app.state.server.endpoints, name, "endpoint")
    provider = credits_provider(ep)
    if provider is None:
        return {"supported": False}
    card = {"supported": True, "manage_url": CREDIT_MANAGE_URLS[provider]}
    try:
        balance = await asyncio.to_thread(_fetch_balance, provider, ep)
    except (EndpointError, httpx.HTTPError) as exc:
        return {**card, "ok": False, "error": str(exc)}
    return {**card, "ok": True, **balance}


def _fetch_balance(provider: str, ep: EndpointConfig) -> dict:
    """The provider's balance as the card's numbers. Raises `EndpointError` for a missing key, a
    refusal or an answer in another shape, and `httpx.HTTPError` when it is unreachable.
    """
    key = resolve_api_key(name=ep.name, api_key=ep.api_key, key_var=ep.key_var,
                          key_env_file=ep.key_env_file, required=False)
    if provider == "openrouter":
        resp = httpx.get(f"{ep.base_url.rstrip('/')}/credits",
                         headers={"Authorization": f"Bearer {key}"}, timeout=_TIMEOUT_S)
    else:
        resp = httpx.post(nanogpt_balance_url(ep.base_url),
                          headers={"x-api-key": key}, timeout=_TIMEOUT_S)
    if resp.status_code != 200:
        raise EndpointError(f"HTTP {resp.status_code}: {resp.text[:200]}")
    try:
        return _parse_balance(provider, resp.json())
    except (ValueError, TypeError) as exc:   # JSONDecodeError is a ValueError
        raise EndpointError(
            f"the balance answer was not the documented shape: {exc}") from exc


def _parse_balance(provider: str, body: object) -> dict:
    """The documented balance answer as numbers; TypeError or ValueError for any other shape
    (a 200 may carry an HTML interstitial).
    """
    if not isinstance(body, dict):
        raise TypeError(f"expected a JSON object, got {type(body).__name__}")
    if provider == "openrouter":   # {"data": {"total_credits": n, "total_usage": n}}
        data = body.get("data") or {}
        if not isinstance(data, dict):
            raise TypeError(f"expected `data` to be an object, got {type(data).__name__}")
        total = float(data.get("total_credits") or 0)
        used = float(data.get("total_usage") or 0)
        return {"total": round(total, 4), "used": round(used, 4),
                "remaining": round(total - used, 4)}
    # nanogpt: {"usd_balance": "9.91856570", "nano_balance": "..."} — strings
    return {"remaining": round(float(body.get("usd_balance") or 0), 4)}
