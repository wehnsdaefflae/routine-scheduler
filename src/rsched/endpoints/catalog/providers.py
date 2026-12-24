"""What a provider's own model listing says: the limits it publishes per model id, the prices,
and the ids it serves.

Every dialect reduces to one answer shape (`Listing`): OpenRouter's public `/models`, Nano-GPT's
detailed listing, CLIProxyAPI's catalog and the OpenAI-shaped `/models` any other gateway serves.
Every reader is opportunistic: a provider that is down, refuses or answers in an unknown shape
reads as UNANSWERED — never an error, never "does not serve this model". What the answers MEAN
is `limits`' and `prices`' business.
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import httpx

from rsched.endpoints.credentials import resolve_api_key
from rsched.endpoints.transport import CONNECT_TIMEOUT
from rsched.endpoints.wire.anthropic_api import API_VERSION

if TYPE_CHECKING:
    from rsched.config import EndpointConfig

log = logging.getLogger("rsched.limits")

_LIMITS_TIMEOUT = 20
_IDS_TIMEOUT = 15

#: One model's published limits: `(context window, output maximum | None)`.
Figures = tuple[int, int | None]
#: What one listing answered: the limits it published, by model id, and the ids it LISTS — not
#: the same set, since a gateway may list a model and publish no figures. `None` for the id set
#: means UNANSWERED.
Listing = tuple[dict[str, Figures], set[str] | None]

#: OpenRouter's public listing: the price source for every model and the catalog of an
#: OpenRouter route behind a gateway. Needs no key.
REFERENCE_URL = "https://openrouter.ai/api/v1/models"
NANOGPT_ORIGIN = "https://nano-gpt.com"
#: CLIProxyAPI's model catalog, grouped by PLAN (`claude`, `codex-plus`, …) — what each
#: subscription login is served.
CLIPROXY_CATALOG_URL = "https://raw.githubusercontent.com/router-for-me/models/HEAD/models.json"

#: A trailing thinking level on an id (`gemini-4-argon-high`): a subscription route serves one
#: model as several ids differing only in the level, and the window belongs to the model.
_LEVEL_SUFFIX = re.compile(r"-(?:minimal|low|medium|high|xhigh|max|thinking)$")
#: A gateway's name for the PAY-PER-USE route of a model it also reaches on a subscription
#: (`claude-opus-5-metered`): the route is the gateway's, the model is the same one.
_METERED_SUFFIX = re.compile(r"-metered$")

NOT_CONFIGURED = "Set the endpoint's base URL first — there is nothing to ask."
UNREACHABLE = "Could not reach the endpoint to list its models."
NOT_A_LISTING = "The endpoint answered, but not with a model listing."


def provider_of(ep: EndpointConfig) -> str:
    """Which listing dialect this endpoint speaks: `openrouter`, `nanogpt`, `openai`, or
    `table` for Anthropic's own API, which the static window table answers for.

    Sniffed from the base URL, never the kind: a subscription proxy speaks the `anthropic` wire
    and may serve a Claude id on a smaller window, so it is read like any gateway.
    """
    base = (ep.base_url or "").lower()
    if ep.kind == "anthropic" and ("api.anthropic.com" in base or not base):
        # Its listing publishes max_input_tokens/max_tokens, which nothing here reads: the
        # static table answers until a direct Anthropic endpoint makes reading it worth it.
        return "table"
    if "openrouter" in base:
        return "openrouter"
    if "nano-gpt.com" in base:
        return "nanogpt"
    return "openai"


def read(provider: str, ep: EndpointConfig) -> Listing:
    """The listing of the models `ep` serves, in the dialect `provider_of` named."""
    if provider == "openrouter":
        return _openrouter(ep)
    if provider == "nanogpt":
        return nanogpt_detailed(_origin(ep.base_url or NANOGPT_ORIGIN))
    if provider == "table":
        return {}, None
    return _openai_generic(ep)


def models_url(ep: EndpointConfig) -> str:
    """The OpenAI-shaped listing route. An `openai` base URL already carries its `/v1`; an
    `anthropic` one does not, because the Messages adapter appends `/v1/messages` itself. A
    wrong route fails silently: a 404 reads like a gateway with no catalog.
    """
    base = (ep.base_url or "").rstrip("/")
    return f"{base}/v1/models" if ep.kind == "anthropic" else f"{base}/models"


def _origin(base_url: str) -> str:
    parts = urlsplit(base_url)
    return f"{parts.scheme}://{parts.netloc}"


def listed_ids(body: dict) -> set[str] | None:
    """Every id in an OpenAI-shaped `{"data": [{"id": …}]}` listing, whether or not its row
    carried limits. None for a shape that is not that listing at all.
    """
    data = body.get("data")
    if not isinstance(data, list):
        return None
    return {str(r["id"]) for r in data if isinstance(r, dict) and r.get("id")}


def get_json(url: str, headers: dict | None = None) -> dict | None:
    """The JSON object at `url`, or None for anything else: unreachable, a non-200, a body that
    is not a JSON object.
    """
    try:
        resp = httpx.get(url, headers=headers or {},
                         timeout=httpx.Timeout(_LIMITS_TIMEOUT, connect=CONNECT_TIMEOUT))
    except httpx.HTTPError as exc:
        log.info("limits: %s unreachable (%s)", url, exc)
        return None
    if resp.status_code != 200:
        log.info("limits: %s answered HTTP %s", url, resp.status_code)
        return None
    try:
        body = resp.json()
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


def _positive(value: object) -> int | None:
    return int(value) if isinstance(value, int | float) and value > 0 else None


def _api_key(ep: EndpointConfig) -> str:
    """The endpoint's key through the adapters' own ladder — "none" for a keyless backend, as
    they send it — or "" when the ladder cannot be walked at all: a listing is still worth
    asking for without one.
    """
    try:
        return resolve_api_key(name=ep.name, api_key=ep.api_key, key_var=ep.key_var,
                               key_env_file=ep.key_env_file, required=False)
    except Exception:
        return ""


# ---- limits, per dialect ------------------------------------------------------------------

def openrouter_figures(row: dict) -> Figures | None:
    """One OpenRouter row's ROUTE figures: `top_provider`'s window and output maximum — the
    provider it routes to, whose window can sit below the row's headline — and the row's own
    window only where the top provider states none.
    """
    top = row.get("top_provider")
    top = top if isinstance(top, dict) else {}
    ctx = _positive(top.get("context_length")) or _positive(row.get("context_length"))
    return (ctx, _positive(top.get("max_completion_tokens"))) if ctx else None


def _openrouter(ep: EndpointConfig) -> Listing:
    """`GET {base_url}/models`, no key needed. Ids are exact — `:free`, `:thinking` and
    `~`-prefixed variants are entries of their own — so an absent id is a stale catalog entry,
    not a miss.
    """
    body = get_json(models_url(ep))
    if body is None:
        return {}, None
    out: dict[str, Figures] = {}
    for row in body.get("data") or []:
        if isinstance(row, dict) and row.get("id") and (fig := openrouter_figures(row)):
            out[str(row["id"])] = fig
    return out, listed_ids(body)


def nanogpt_detailed(origin: str = NANOGPT_ORIGIN) -> Listing:
    """Nano-GPT's detailed listing (`/api/v1/models?detailed=true`, no key): the OpenAI-shaped
    route plus `context_length` / `max_output_tokens` per row, which the plain route lacks.
    """
    body = get_json(f"{origin}/api/v1/models?detailed=true")
    if body is None or not isinstance(body.get("data"), list):
        return {}, None
    out: dict[str, Figures] = {}
    for row in body["data"]:
        ctx = _positive(row.get("context_length")) if isinstance(row, dict) else None
        if ctx and row.get("id"):
            out[str(row["id"])] = (ctx, _positive(row.get("max_output_tokens")))
    return out, listed_ids(body)


def _openai_generic(ep: EndpointConfig) -> Listing:
    """The OpenAI-shaped `/models`. The spec carries no limits, but vLLM adds `max_model_len`
    and several gateways `context_length`; a bare list is a miss, never a failure.
    """
    key = _api_key(ep)
    body = get_json(models_url(ep), {"Authorization": f"Bearer {key}"} if key else None)
    if body is None:
        return {}, None
    out: dict[str, Figures] = {}
    for row in body.get("data") or []:
        if not isinstance(row, dict) or not row.get("id"):
            continue
        ctx = row.get("max_model_len") or row.get("context_length")
        if isinstance(ctx, int | float) and ctx > 0:
            out[str(row["id"])] = (int(ctx), None)
    return out, listed_ids(body)


def cliproxy_groups() -> dict:
    """CLIProxyAPI's catalog, `{plan: [row, …]}`, or {} when it is unreachable."""
    return get_json(CLIPROXY_CATALOG_URL) or {}


def cliproxy_figures(row: dict) -> Figures | None:
    """One CLIProxyAPI row's figures: `context_length` / `max_completion_tokens`, or Gemini's
    own `inputTokenLimit` / `outputTokenLimit`.
    """
    out = row.get("max_completion_tokens") or row.get("outputTokenLimit")
    ctx = row.get("context_length") or row.get("inputTokenLimit")
    if not (isinstance(ctx, int | float) and ctx > 0):
        return None
    return int(ctx), int(out) if isinstance(out, int | float) and out > 0 else None


# ---- the reference catalog and prices -----------------------------------------------------

def reference_name(model_id: str) -> str:
    """A model id reduced to the name vendors share: its last path segment, lower-cased, with
    any `:variant`, a gateway's trailing `-metered` and then one trailing thinking level
    removed — a proxy's `gemini-4-argon-high` and OpenRouter's `google/gemini-4-argon` are one
    name.
    """
    name = model_id.lower().rsplit("/", 1)[-1].split(":", 1)[0]
    return _LEVEL_SUFFIX.sub("", _METERED_SUFFIX.sub("", name))


def fetch_reference() -> dict | None:
    """The public reference catalog's whole listing, or None when it is unreachable."""
    return get_json(REFERENCE_URL)


def nanogpt_models(ep: EndpointConfig) -> dict[str, dict]:
    """Nano-GPT's own `/api/models` text-model rows by id — where its prices are — or {} when
    it did not answer in the shape it publishes.
    """
    body = get_json(f"{_origin(ep.base_url or NANOGPT_ORIGIN)}/api/models")
    models = body.get("models") if isinstance(body, dict) else None
    text = models.get("text") if isinstance(models, dict) else None
    return {str(k): v for k, v in text.items() if isinstance(v, dict)} \
        if isinstance(text, dict) else {}


# ---- the ids an endpoint serves, for the console's pickers --------------------------------

def list_ids(ep: EndpointConfig) -> dict:
    """The model ids the endpoint ITSELF says it serves: `{"ok": True, "ids": [sorted…]}` or
    `{"ok": False, "error": <one fixed line>}`.

    Never an exception, and never a key, a credentialed URL or an upstream body in the answer.
    An empty list means "nothing offered", never "does not exist".
    """
    if not (ep.base_url or "").strip():
        return {"ok": False, "error": NOT_CONFIGURED}
    provider = provider_of(ep)
    if provider in ("openrouter", "nanogpt"):
        _limits, ids = read(provider, ep)
        return _ids_answer(ids) if ids is not None else {"ok": False, "error": UNREACHABLE}
    return _ids_from_gateway(ep)


def _ids_answer(ids: set[str] | None) -> dict:
    if ids is None:
        return {"ok": False, "error": NOT_A_LISTING}
    return {"ok": True, "ids": sorted(ids)}


def _ids_from_gateway(ep: EndpointConfig) -> dict:
    """`GET <models route>` with both spellings of the credential a gateway accepts, each
    failure answered with its own fixed line.
    """
    key = _api_key(ep)
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    if key and ep.kind == "anthropic":
        headers.update({"x-api-key": key, "anthropic-version": API_VERSION})
    try:
        resp = httpx.get(models_url(ep), headers=headers, follow_redirects=False,
                         timeout=httpx.Timeout(_IDS_TIMEOUT, connect=CONNECT_TIMEOUT))
    except httpx.HTTPError:
        return {"ok": False, "error": UNREACHABLE}
    if resp.status_code != 200:
        return {"ok": False, "error": f"The endpoint's model listing answered HTTP "
                                      f"{resp.status_code}; check its key."}
    try:
        body = resp.json()
    except ValueError:
        return {"ok": False, "error": NOT_A_LISTING}
    return _ids_answer(listed_ids(body) if isinstance(body, dict) else None)
