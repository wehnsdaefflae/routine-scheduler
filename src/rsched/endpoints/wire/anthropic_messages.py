"""How the engine's message list becomes a Messages API request: the system split, role merging,
media blocks, native tool turns and cache markers. Pure functions of what they are given; the
transport (`anthropic_api`) decides which apply to a call.

Every rendering is deterministic and positional — a past call's id is its index in the merged
list — so the cached prefix holds and nothing beyond the engine's own list is stored.
"""

from __future__ import annotations

import copy
import json

from rsched.endpoints.base import Message
from rsched.endpoints.media_types import attachment_b64, modality_of, unavailable_note

#: How much leading text a one-shot call's placement claim may cover: ~250 tokens, below the
#: minimum prefix any current Claude model caches at all, so the claim itself writes nothing.
CLAIM_SLICE_CHARS = 1_000

EPHEMERAL = {"type": "ephemeral"}


def split_system(messages: list[Message]) -> tuple[str, list[Message]]:
    """The leading system message(s) joined, and the rest: this API takes the system prompt as
    its own field.
    """
    system_parts: list[str] = []
    rest: list[Message] = []
    for m in messages:
        if m["role"] == "system" and not rest:
            system_parts.append(m["content"])
        else:
            rest.append(m)
    return "\n\n".join(system_parts), rest


def merge_consecutive(messages: list[Message]) -> list[Message]:
    """`messages` with each run of one role merged into a single message, text joined and
    `media` carried forward: the API requires alternating roles, and the engine legitimately
    produces consecutive user messages (an observation and an injection).
    """
    merged: list[Message] = []
    for m in messages:
        if merged and merged[-1]["role"] == m["role"]:
            prev = merged[-1]
            combined = {"role": m["role"], "content": prev["content"] + "\n\n" + m["content"]}
            media = (prev.get("media") or []) + (m.get("media") or [])
            if media:
                combined["media"] = media
            merged[-1] = combined
        else:
            merged.append(dict(m))
    return merged


def content_blocks(content: str, media: list[dict]) -> list[dict]:
    """A message's text and `media` list as content blocks: the text first, then each file as
    a base64 image or document block.
    """
    blocks: list[dict] = [{"type": "text", "text": content}] if content else []
    for item in media:
        mime = item["media_type"]
        try:
            data = attachment_b64(item)
        except OSError as exc:
            blocks.append({"type": "text", "text": unavailable_note(item, exc)})
            continue
        source = {"type": "base64", "media_type": mime, "data": data}
        blocks.append({"type": "document" if modality_of(mime) == "pdf" else "image",
                       "source": source})
    return blocks


def render_media(messages: list[Message]) -> list[Message]:
    """`messages` with each `media` list rendered into block-form content and the engine-side
    key dropped. A text-only message keeps its plain string content, which is cache-stable.
    """
    out: list[Message] = []
    for m in messages:
        if m.get("media"):
            out.append({"role": m["role"],
                        "content": content_blocks(m.get("content", ""), m["media"])})
        else:
            out.append({"role": m["role"], "content": m["content"]})
    return out


def _call_input(content: object) -> dict | None:
    """The tool input an assistant message IS — its whole text one JSON object — or None."""
    if not isinstance(content, str):
        return None
    try:
        obj = json.loads(content)
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def _result_of(call_id: str, content: object) -> list[dict]:
    """A user message as the result of `call_id`: its text inside the `tool_result`, any image or
    document blocks after it — the API wants every tool_result first in its message.
    """
    if isinstance(content, str):
        return [{"type": "tool_result", "tool_use_id": call_id, "content": content}]
    blocks = content if isinstance(content, list) else []
    text = [b for b in blocks if b.get("type") == "text"]
    result: dict = {"type": "tool_result", "tool_use_id": call_id}
    if text:
        result["content"] = text
    return [result, *(b for b in blocks if b.get("type") != "text")]


def native_turns(messages: list[Message], tool: str) -> list[Message]:
    """`messages` (merged, media rendered) with each past action as a `tool_use` of `tool` and
    the message after it as that call's `tool_result`.

    A model on `auto` that reads its own history as JSON TEXT imitates it and writes its next
    action as text, which ends nothing; shown calls, it ends its reply at one. A message that
    is not exactly one JSON object stays text, and so does a call with no message after it —
    the API refuses a call without its result.
    """
    out: list[Message] = []
    call_id: str | None = None
    for index, m in enumerate(messages):
        call = _call_input(m["content"]) if m["role"] == "assistant" else None
        if call is not None:
            call_id = f"rs_{index:05d}"
            out.append({"role": "assistant", "content": [
                {"type": "tool_use", "id": call_id, "name": tool, "input": call}]})
            continue
        if call_id is not None and m["role"] == "user":
            out.append({"role": "user", "content": _result_of(call_id, m["content"])})
        else:
            out.append(m)
        call_id = None
    if call_id is not None:
        out[-1] = messages[-1]
    return out


def mark_tail(messages: list[Message]) -> list[Message]:
    """`messages` with the moving cache breakpoint on the LAST one — on its last block when it
    is already a block list. The prefix is append-only, so each turn matches the previous
    turn's breakpoint and only the newest exchange is fresh input.
    """
    if not messages:
        return messages
    out = [dict(m) for m in messages]
    last = out[-1]
    content = last.get("content")
    if isinstance(content, str):
        out[-1] = {"role": last["role"],
                   "content": [{"type": "text", "text": content,
                                "cache_control": {"type": "ephemeral"}}]}
    elif isinstance(content, list) and content:
        blocks = [dict(b) for b in content]
        blocks[-1] = {**blocks[-1], "cache_control": {"type": "ephemeral"}}
        out[-1] = {"role": last["role"], "content": blocks}
    return out


def _claimed_text(text: str) -> list[dict]:
    """`text` as text blocks the claim marker can ride without covering it: the FIRST block at
    most CLAIM_SLICE_CHARS long and marked, the rest unmarked after it. The cut falls after the
    slice's last line break, else its last space, so the blocks join back into exactly `text`.
    A text that is short already, or one no cut leaves two non-blank halves of (the API refuses
    a whitespace-only text block), is one marked block — a short one is below the minimum anyway.
    """
    whole = [{"type": "text", "text": text, "cache_control": dict(EPHEMERAL)}]
    if len(text) <= CLAIM_SLICE_CHARS:
        return whole
    window = text[:CLAIM_SLICE_CHARS]
    cut = window.rfind("\n") + 1 or window.rfind(" ") + 1 or CLAIM_SLICE_CHARS
    head, tail = text[:cut], text[cut:]
    if not head.strip() or not tail.strip():
        return whole
    return [{"type": "text", "text": head, "cache_control": dict(EPHEMERAL)},
            {"type": "text", "text": tail}]


def claim_placement(body: dict) -> dict:
    """A ONE-SHOT body with one cache marker on the SMALLEST prefix it has: the tool definition
    when there is one (tools lead the prefix), else a short leading slice of the system prompt,
    else of the first message — its opening image when it opens with one.

    Sending no marker is not "no caching" on every wire: a proxy that adds its own breakpoints
    to a request carrying none bills a one-shot prefix as a cache WRITE. One marker of the
    caller's own, on a prefix below the minimum cacheable size, claims placement and writes
    nothing.
    """
    if body.get("tools"):
        return {**body, "tools": [{**body["tools"][0], "cache_control": dict(EPHEMERAL)},
                                  *body["tools"][1:]]}
    if body.get("system"):
        return {**body, "system": _claimed_text(body["system"])}
    messages = body.get("messages") or []
    if not messages:
        return body
    first = messages[0]
    content = first["content"]
    if isinstance(content, str):
        blocks = _claimed_text(content)
    elif content and content[0].get("type") == "text":
        blocks = [*_claimed_text(content[0]["text"]), *content[1:]]
    else:
        blocks = [{**content[0], "cache_control": dict(EPHEMERAL)}, *content[1:]]
    return {**body, "messages": [{**first, "content": blocks}, *messages[1:]]}


def strip_cache_control(body: dict) -> dict:
    """`body` without any cache marker, for a gateway that rejects them; a block-form system
    prompt collapses back into its string.
    """
    out = copy.deepcopy(body)

    def scrub(node):
        if isinstance(node, dict):
            node.pop("cache_control", None)
            for v in node.values():
                scrub(v)
        elif isinstance(node, list):
            for v in node:
                scrub(v)
    scrub(out)
    if isinstance(out.get("system"), list):
        # joined with NOTHING: the only multi-block system is one `_claimed_text` cut out of a
        # single string, and any separator would insert text at the cut
        out["system"] = "".join(b.get("text", "") for b in out["system"])
    return out
