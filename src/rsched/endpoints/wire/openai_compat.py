"""The OpenAI-compatible chat-completions adapter: OpenRouter, vLLM, an Otari gateway, OpenAI.

A schema is requested through `response_format` (the endpoint's `schema_mode`; `none` asks for
nothing). A field the provider rejects — `response_format`, `reasoning`, `cache_control` — or a
`max_tokens` it says the balance cannot afford earns ONE degraded retry; the schema guard
downstream still validates every reply. Caching is implicit on this wire, except for models that
cache only on an explicit breakpoint. Media rendering is `openai_media`.
"""

from __future__ import annotations

import json
import logging
import re

import httpx

from rsched.config import EndpointConfig
from rsched.endpoints.base import DEFAULT_TIMEOUT, Completion, EndpointError, Message
from rsched.endpoints.credentials import resolve_api_key
from rsched.endpoints.media_types import supports_media_type
from rsched.endpoints.transport import json_or_raise, post_json, raise_for_status, with_retries
from rsched.endpoints.usage import reading as usage_reading

from .openai_media import render_media

log = logging.getLogger("rsched.endpoints.openai")

#: The words by which a 400 names the structured-output field. A gateway may reword a provider's
#: refusal as "…does not support the requested response format", the field's name with a space.
_RF_ERROR_HINTS = ("response_format", "response format", "json_schema", "structured")

#: A credit-metered provider answers 402 when the REQUESTED max_tokens costs more than the
#: balance, naming what would fit ("…but can only afford 9590"). One retry at that ceiling
#: turns a run-killing failure into a shorter completion.
_AFFORD_RE = re.compile(r"can only afford\s+(\d+)", re.IGNORECASE)
#: Below this a retry is pointless: the reply would be too short to carry an action.
_MIN_AFFORDABLE_TOKENS = 600

_THINK_RE = re.compile(r"<think>.*?</think>\s*", re.DOTALL)

#: What THIS WIRE carries, whatever the model: `input_audio` exists, no agreed video part does.
WIRE_AUDIO = True
WIRE_VIDEO = False

#: Aggregator id prefixes whose upstream caches ONLY on an explicit breakpoint; everything
#: else on this wire caches implicitly on a byte-stable prefix.
_EXPLICIT_CACHE_PREFIXES = ("anthropic/",)


def _needs_explicit_cache(model: str) -> bool:
    return model.lstrip("~").startswith(_EXPLICIT_CACHE_PREFIXES)


def _strip_think(text: str) -> str:
    """`text` without its closed `<think>…</think>` blocks: hybrid-thinking models inline
    their scratchpad in `content`, and the engine needs the answer. An UNCLOSED `<think>` (the
    output cap hit mid-thought) leaves the text untouched — better a visible schema retry than
    silently deleting the only content the model produced.
    """
    if "<think>" not in text:
        return text
    return _THINK_RE.sub("", text).lstrip()


class OpenAICompatEndpoint:
    """One configured `kind: openai` endpoint. Its `extra_body` merges into every request
    (aggregator routing).
    """

    def __init__(self, cfg: EndpointConfig):
        self.name = cfg.name
        self.base_url = cfg.base_url.rstrip("/")
        self.api_key = cfg.api_key
        self.key_env_file = cfg.key_env_file
        self.key_var = cfg.key_var
        self.schema_mode = cfg.schema_mode
        self.temperature = cfg.temperature
        self.extra_body = dict(cfg.extra_body)

    def supports_media(self, media_type: str, *, multimodal: bool, audio: bool,
                       video: bool) -> bool:
        """Images when the resolved model is multimodal, and audio (`input_audio`) where the
        model's `audio` bit says so. Never a PDF — support is spotty across providers, so it
        routes to the vision util — and never video.
        """
        return supports_media_type(media_type, multimodal=multimodal, pdf=False,
                                   audio=audio and WIRE_AUDIO, video=video and WIRE_VIDEO)

    def resolve_key(self) -> str:
        """The key a request authenticates with; "none" for a keyless local backend."""
        return resolve_api_key(name=self.name, api_key=self.api_key, key_var=self.key_var,
                               key_env_file=self.key_env_file, required=False)

    def _response_format(self, schema: dict | None) -> dict | None:
        if schema is None or self.schema_mode == "none":
            return None
        return {
            "type": "json_schema",
            "json_schema": {"name": "action", "schema": schema, "strict": True},
        }

    def complete(self, messages: list[Message], *, model: str, schema: dict | None = None,
                 effort: str | None = None, max_tokens: int | None = None,
                 timeout: int = DEFAULT_TIMEOUT,
                 cacheable: bool = True,
                 temperature: float | None = None) -> Completion:
        temp = temperature if temperature is not None else self.temperature  # the model's wins
        if any(m.get("media") for m in messages):
            messages = render_media(messages)
        body: dict = {"model": model, "messages": messages, **self.extra_body}
        if "openrouter" in self.base_url:
            # usage accounting: the response's usage block then carries the billed cost
            body.setdefault("usage", {"include": True})
            if cacheable and _needs_explicit_cache(model):
                # The top-level field marks the last cacheable block, the same moving tail
                # breakpoint the Anthropic adapter places. A request, not a guarantee: read
                # `cache_read_share` to know it took.
                body["cache_control"] = {"type": "ephemeral"}
        if temp is not None:
            body["temperature"] = temp
        if max_tokens:
            body["max_tokens"] = max_tokens
        if effort:
            # the role's effort, folded onto the three levels the reasoning knob knows
            body["reasoning"] = {"effort": "low" if effort == "low" else
                                 "high" if effort in ("high", "xhigh", "max") else "medium"}
        rf = self._response_format(schema)
        if rf:
            body["response_format"] = rf
        headers = {"Authorization": f"Bearer {self.resolve_key()}"}

        def call() -> Completion:
            resp = self._post(body, headers, timeout)
            if resp.status_code == 400:
                low = resp.text.lower()
                degraded = dict(body)
                if "response_format" in degraded and any(h in low for h in _RF_ERROR_HINTS):
                    degraded.pop("response_format")
                if "reasoning" in degraded and "reasoning" in low:
                    degraded.pop("reasoning")
                if "cache_control" in degraded and "cache_control" in low:
                    degraded.pop("cache_control")
                if degraded.keys() != body.keys():
                    resp = self._post(degraded, headers, timeout)
            elif resp.status_code == 402 and (afford := _AFFORD_RE.search(resp.text)):
                # Priced out and told what fits. Below the floor the 402 stands and failover
                # takes over.
                affordable = int(afford.group(1))
                if affordable >= _MIN_AFFORDABLE_TOKENS and affordable < (max_tokens or 0):
                    log.warning("%s: 402 priced out at max_tokens=%s; retrying at %s",
                                self.name, max_tokens, affordable)
                    alt = self._post({**body, "max_tokens": affordable}, headers, timeout)
                    if alt.status_code == 200:
                        resp = alt
            elif resp.status_code == 503 and "response_format" in body:
                # A schema-incapable backend may reject `response_format` with a 503 that
                # never names it. The retry is adopted only if it clears: a genuine outage
                # still 503s into `_parse`'s retryable path.
                alt = self._post({k: v for k, v in body.items() if k != "response_format"},
                                 headers, timeout)
                if alt.status_code == 200:
                    resp = alt
            return self._parse(resp)

        return with_retries(call)

    def _post(self, body: dict, headers: dict, timeout: int) -> httpx.Response:
        return post_json(f"{self.base_url}/chat/completions", body, headers, timeout,
                         name=self.name)

    def _parse(self, resp: httpx.Response) -> Completion:
        raise_for_status(resp, self.name)
        data = json_or_raise(resp, self.name)
        try:
            message = data["choices"][0]["message"]
            text = message.get("content") or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise EndpointError(
                f"{self.name}: malformed response: {json.dumps(data)[:300]}") from exc
        text = _strip_think(text)
        if not text.strip():
            # A reasoning model may spend its whole output budget thinking and leave content
            # empty; the answer then often sits in `reasoning` or `reasoning_content`.
            text = message.get("reasoning") or message.get("reasoning_content") or ""
        usage = data.get("usage") or {}
        # This wire's own fact: `prompt_tokens` is the TOTAL and cached/written tokens are its
        # breakdown, so both are subtracted to leave the fresh input.
        details = usage.get("prompt_tokens_details") or {}
        cached = int(details.get("cached_tokens") or 0)
        written = int(details.get("cache_write_tokens") or 0)
        out = usage_reading(usage,
                            fresh_in=int(usage.get("prompt_tokens") or 0) - cached - written,
                            out=int(usage.get("completion_tokens") or 0),
                            cached_in=cached, cache_write=written)
        stop = str(data["choices"][0].get("finish_reason") or "")
        stop_details: dict = {}
        refusal = message.get("refusal")
        if not text.strip() and isinstance(refusal, str) and refusal.strip():
            # The spec's refusal field: content is null and finish_reason often "stop", so it
            # is promoted, or the decline would read as an empty completion.
            stop = "refusal"
            stop_details = {"explanation": refusal.strip()}
        return Completion(text=text, usage=out, provider=str(data.get("provider") or ""),
                          stop_reason=stop, stop_details=stop_details)
