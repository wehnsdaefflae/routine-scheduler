"""The Anthropic Messages adapter — a WIRE, not a provider: the same transport serves the API, a
subscription proxy and a gateway.

A schema is enforced through one tool, `action`, offered on `auto` so thinking and effort reach
the model and a reply may chain calls; every readable call is kept, in reply order. An `auto`
reply no action can be read from is re-asked ONCE, forced. Each optional field a model may
refuse rides the body and is degraded when a 400 names it. Rendering is `anthropic_messages`.
"""

from __future__ import annotations

import logging

import httpx

from rsched.config import DEFAULT_MODEL_MAX_TOKENS, EndpointConfig
from rsched.endpoints.base import DEFAULT_TIMEOUT, Completion, EndpointError, Message
from rsched.endpoints.credentials import resolve_api_key
from rsched.endpoints.media_types import supports_media_type
from rsched.endpoints.transport import json_or_raise, post_json, raise_for_status, with_retries
from rsched.endpoints.usage import reading as usage_reading
from rsched.endpoints.usage import summed

from .anthropic_messages import (
    EPHEMERAL,
    claim_placement,
    mark_tail,
    merge_consecutive,
    native_turns,
    render_media,
    split_system,
    strip_cache_control,
)

log = logging.getLogger("rsched.endpoints.anthropic")

API_VERSION = "2023-06-01"

#: What THIS WIRE carries, whatever the model: it has no audio or video block.
WIRE_AUDIO = False
WIRE_VIDEO = False

#: The tool a schema is offered as.
ACTION_TOOL = "action"

#: Optional top-level fields and the words in a 400's body that name each. `cache_control` and
#: `tool_choice` are handled in `_degrade` itself.
_DROPPABLE = (
    ("output_config", ("effort", "output_config")),
    ("temperature", ("temperature",)),
)

#: The forced tool_choice: what an endpoint configured `tool_choice: forced` sends, and the
#: one re-ask of an unreadable `auto` reply. Thinking is allowed only on `auto`, so forcing
#: makes a configured effort meaningless, and the newest models refuse it outright.
_FORCED = {"type": "tool", "name": ACTION_TOOL}

#: The tool_choice a schema'd call sends by default: a reply may carry SEVERAL calls.
_AUTO = {"type": "auto"}


def _usage(raw: dict) -> dict:
    """The Messages API's usage block as a reading. This wire's own fact: `input_tokens`
    already EXCLUDES cache traffic, so it is the fresh input as it stands.
    """
    return usage_reading(raw,
                         fresh_in=int(raw.get("input_tokens") or 0),
                         out=int(raw.get("output_tokens") or 0),
                         cached_in=int(raw.get("cache_read_input_tokens") or 0),
                         cache_write=int(raw.get("cache_creation_input_tokens") or 0))


def _describe(blocks: list[dict]) -> str:
    """What a reply no action could be read from carried: each block's type, plus a tool
    call's name and the TYPE of its input — never a value, so nothing a model wrote or thought
    reaches the transcript through this line.
    """
    parts = []
    for block in blocks:
        kind = str(block.get("type") or "untyped")
        if kind == "tool_use":
            kind += (f" {str(block.get('name') or '')[:80]!r}"
                     f" (input: {type(block.get('input')).__name__})")
        parts.append(kind)
    return ", ".join(parts) or "no content blocks"


def _degrade(body: dict, error: str) -> dict | None:
    """`body` with every optional field this 400 names degraded, or None when it names none
    still being sent — then the 400 stands. A forced tool_choice is first unforced and dropped
    only if that is refused too; every other field is dropped. Each call changes at least one
    field and none comes back, so a caller looping on it ends.
    """
    low = error.lower()
    out = {key: value for key, value in body.items()
           if not any(key == field and any(h in low for h in hints)
                      for field, hints in _DROPPABLE)}
    if "tool_choice" in low and "tool_choice" in out:
        if out["tool_choice"] == _AUTO:   # a gateway that does not know the field
            del out["tool_choice"]
        else:
            out["tool_choice"] = _AUTO
    if "cache_control" in low:   # a proxy/old gateway that rejects caching
        out = strip_cache_control(out)
    return out if out != body else None


class AnthropicEndpoint:
    """One configured `kind: anthropic` endpoint. Effort rides `output_config`; the endpoint's
    `tool_choice: forced` keeps a model validated on the forced route there.
    """

    def __init__(self, cfg: EndpointConfig):
        self.name = cfg.name
        self.base_url = (cfg.base_url or "https://api.anthropic.com").rstrip("/")
        self.api_key = cfg.api_key
        self.key_env_file = cfg.key_env_file
        self.key_var = cfg.key_var
        self.temperature = cfg.temperature
        self.tool_choice = cfg.tool_choice

    def supports_media(self, media_type: str, *, multimodal: bool, audio: bool,
                       video: bool) -> bool:
        """Images and PDFs (document blocks) when the resolved model is multimodal; never audio
        or video, however the catalog model is configured.
        """
        return supports_media_type(media_type, multimodal=multimodal, pdf=True,
                                   audio=audio and WIRE_AUDIO, video=video and WIRE_VIDEO)

    def resolve_key(self) -> str:
        """The key a request authenticates with. This wire requires one: a miss raises."""
        return resolve_api_key(name=self.name, api_key=self.api_key, key_var=self.key_var,
                               key_env_file=self.key_env_file, required=True)

    def complete(self, messages: list[Message], *, model: str, schema: dict | None = None,
                 effort: str | None = None, max_tokens: int | None = None,
                 timeout: int = DEFAULT_TIMEOUT,
                 temperature: float | None = None, cacheable: bool = True) -> Completion:
        system, rest = split_system(messages)
        rendered = render_media(merge_consecutive(rest))
        if schema is not None and self.tool_choice != "forced":
            # A forced route keeps text history: forcing already allows one call and nothing else.
            rendered = native_turns(rendered, ACTION_TOOL)
        body: dict = {
            "model": model,
            # a call that passes no cap gets what an unset catalog model resolves to
            "max_tokens": max_tokens or DEFAULT_MODEL_MAX_TOKENS,
            "messages": (mark_tail(rendered) if cacheable else rendered),
        }
        temp = temperature if temperature is not None else self.temperature  # the model's wins
        if temp is not None:
            body["temperature"] = temp
        if system:
            # static per run, so a cache breakpoint — which needs the block form
            body["system"] = ([{"type": "text", "text": system,
                                "cache_control": dict(EPHEMERAL)}] if cacheable
                              else system)
        if effort:
            body["output_config"] = {"effort": effort}
        if schema is not None:
            tool: dict = {"name": ACTION_TOOL,
                          "description": "Return the next action as structured data.",
                          "input_schema": schema}
            if cacheable:
                tool["cache_control"] = dict(EPHEMERAL)   # static per run, so a breakpoint
            body["tools"] = [tool]
            body["tool_choice"] = dict(_FORCED if self.tool_choice == "forced"
                                       else _AUTO)
        if not cacheable:
            # a one-shot call must not write a cache it will never read
            body = claim_placement(body)
        headers = {"x-api-key": self.resolve_key(), "anthropic-version": API_VERSION}
        sent = body

        def call() -> Completion:
            # A 400 names ONE field and a model may refuse several, so degrade until it names
            # nothing still sent. `sent` outlives the attempt, so a retry keeps the degrades.
            nonlocal sent
            resp = self._post(sent, headers, timeout)
            while resp.status_code == 400 and (smaller := _degrade(sent, resp.text)) is not None:
                sent = smaller
                resp = self._post(sent, headers, timeout)
            completion = self._parse(resp)
            if "unread" in completion.stop_details and sent.get("tool_choice") != _FORCED \
                    and "tools" in sent:
                return self._reask_forced(sent, headers, timeout, completion)
            return completion

        return with_retries(call)

    def _reask_forced(self, sent: dict, headers: dict, timeout: int,
                      unread: Completion) -> Completion:
        """An `auto` reply no action could be read from, asked ONCE more with the tool forced.
        A forced answer may run at the upstream's default effort, so it is marked
        (`stop_details["forced_reask"]`) and its usage is both requests'; when the re-ask fails
        or is unreadable too, the first reply is returned as it was.
        """
        what = unread.stop_details["unread"]
        log.warning("%s: an auto reply carried no readable action (%s) — re-asking forced",
                    self.name, what)
        try:
            again = self._parse(self._post({**sent, "tool_choice": dict(_FORCED)}, headers,
                                           timeout))
        except EndpointError as exc:
            log.warning("%s: the forced re-ask failed too: %s", self.name, exc)
            return unread
        if again.parsed is None and not again.text.strip():
            return unread
        return Completion(text=again.text, parsed=again.parsed,
                          parsed_rest=again.parsed_rest,
                          usage=summed(unread.usage, again.usage),
                          stop_reason=again.stop_reason,
                          stop_details={**again.stop_details, "forced_reask": what})

    def _post(self, body: dict, headers: dict, timeout: int) -> httpx.Response:
        return post_json(f"{self.base_url}/v1/messages", body, headers, timeout,
                         name=self.name)

    def _parse(self, resp: httpx.Response) -> Completion:
        raise_for_status(resp, self.name)
        data = json_or_raise(resp, self.name)
        blocks = data.get("content") or []
        calls = [b.get("input") for b in blocks
                 if b.get("type") == "tool_use" and b.get("name") == ACTION_TOOL]
        texts = [b.get("text", "") for b in blocks if b.get("type") == "text"]
        # Every readable call is kept — `parsed` the first, `parsed_rest` the rest — never
        # dropped, or the false-claim guard goes blind on this channel.
        objects = [c for c in calls if isinstance(c, dict)]
        parsed = objects[0] if calls and isinstance(calls[0], dict) else None
        rest = objects[1:] if parsed is not None else []
        if rest:
            log.info("%s: a reply chained %d action calls despite the one-call choice — all of "
                     "them run, in wire order (F754)", self.name, len(objects))
        stop = str(data.get("stop_reason") or "")
        # the API fills stop_details only on a "refusal"; it says WHY a classifier declined
        raw = data.get("stop_details")
        details = raw if isinstance(raw, dict) else {}
        if parsed is None and not "".join(texts).strip() and stop != "refusal":
            details = {**details, "unread": _describe(blocks)}
        return Completion(
            text="\n".join(texts),
            parsed=parsed,
            parsed_rest=rest,
            usage=_usage(data.get("usage") or {}),
            stop_reason=stop,
            stop_details=details,
        )
