"""Keeping a long run inside its window: how big a prompt is, and the two ways it is made smaller.

`maybe_compact` elides the conversation's middle behind a one-line-per-turn digest (a model
archives the same middle to `history/` separately, engine/loop/archival.py); `clamp_to_cap` cuts
oversized message bodies in place where eliding was not enough. Both rewrite the message list,
a deliberate break of the prompt cache. Neither decides WHEN: the caller hands in the cap.
"""

from __future__ import annotations

import json

from rsched.endpoints.window import window_ceiling_tokens
from rsched.engine.actions.canon import brief_value

from . import contractnote

#: The share of the window a prompt may fill before it is compacted.
COMPACT_AT_FRACTION = 0.6
#: The same once the provider demonstrably serves cache hits: carried context is then cheap,
#: while a compaction rewrites the prefix and loses the whole cache.
COMPACT_AT_FRACTION_CACHED = 0.8

KEEP_HEAD_MSGS = 6    # system + kickoff + the first 2 turn pairs
KEEP_TAIL_MSGS = 24   # the last 12 turn pairs

#: What one attached image is taken to cost.
_MEDIA_TOKENS_EST = 1_200

#: The smallest body, in UTF-8 bytes, worth truncating: anything shorter is a structural message
#: whose loss would mangle the conversation for little room.
_CLAMP_MIN_BODY = 2_000

_CLAMP_MARKER = ("\n\n[… {n} chars elided by window clamp — the full text is in this run's "
                 "transcript.jsonl; read_file the run's history/ if it was archived …]")


def estimate_input_tokens(messages: list[dict]) -> int:
    """What this prompt is taken to cost: 3.5 UTF-8 bytes per token (bytes, so non-ASCII text is
    not counted as cheaply as English) plus framing and media. An estimate, never a tokenizer's
    count; `prompt/window.py` calibrates it against what the provider reports.
    """
    return sum((len(m["content"].encode("utf-8")) * 2 + 6) // 7 + 16
               + _MEDIA_TOKENS_EST * len(m.get("media") or []) for m in messages)


def input_cap_tokens(context_tokens: int, max_output_tokens: int, *, cached: bool) -> float:
    """The prompt size past which the middle is archived, with the output reserved apart."""
    fraction = COMPACT_AT_FRACTION_CACHED if cached else COMPACT_AT_FRACTION
    return min(fraction * context_tokens, window_ceiling_tokens(context_tokens, max_output_tokens))


def turn_record(turn: int, action: dict) -> dict:
    """What is remembered of one turn once its messages are elided.

    The live loop and a resumed leg's replay both build it here, so their digests read alike. The
    brief is stored whole, because the assist predicates read a written path off it.
    """
    return {"turn": turn, "kind": action.get("kind", "?"), "brief": brief_value(action),
            "say": action.get("say", "")}


def digest_line(record: dict) -> str:
    """One turn as a line of the record: its kind, its brief cut short and quoted, its `say`."""
    brief = json.dumps(str(record["brief"])[:80], ensure_ascii=False)
    return f'turn {record["turn"]}: {record["kind"]} {brief} — say: "{record["say"][:120]}"'


def maybe_compact(messages: list[dict], turn_records: list[dict], cap_tokens: float
                  ) -> tuple[list[dict], dict | None]:
    """`(messages, info)` with the middle behind a digest when the prompt is over `cap_tokens`;
    the list unchanged and None when it is not, or has no middle. The input list is untouched.

    The cap is the caller's and never re-derived: a second, stricter gate here would make passes
    the caller triggered do nothing. A cap of 0 is a dry run (`boundary.assess`).
    """
    if estimate_input_tokens(messages) <= cap_tokens:
        return messages, None
    if len(messages) <= KEEP_HEAD_MSGS + KEEP_TAIL_MSGS:
        return messages, None
    head = messages[:KEEP_HEAD_MSGS]
    tail = messages[-KEEP_TAIL_MSGS:]
    elided = len(messages) - len(head) - len(tail)
    # The turns whose messages fell in the middle: neither the head's two nor the tail's twelve.
    first_kept_tail_turn = (max((r["turn"] for r in turn_records), default=0)
                            - KEEP_TAIL_MSGS // 2 + 1)
    lines = [digest_line(r) for r in turn_records if 2 < r["turn"] < first_kept_tail_turn]
    digest = ("CONTEXT COMPACTED — this replaces the elided middle of the conversation "
              f"({elided} messages). One line per elided turn:\n" + "\n".join(lines))
    new_messages = [*head, {"role": "user", "content": digest}, *tail]
    info = {"elided_messages": elided, "digest_chars": len(digest),
            "before_estimated_tokens": estimate_input_tokens(messages),
            "after_estimated_tokens": estimate_input_tokens(new_messages)}
    return new_messages, info


def clamp_to_cap(messages: list[dict], context_tokens: int, max_output_tokens: int
                 ) -> dict | None:
    """The last resort: truncate the largest message bodies in place, each with a visible marker,
    until the prompt fits under the hard token ceiling. Returns what it did, or None when it
    trimmed nothing.

    Eliding the middle cannot shrink the retained head and tail, and a completion over the
    ceiling fails without a retry. The full text stays in the transcript. The system prompt
    (message 0) is never cut: it holds the recipe's contract, the transcript does not carry it,
    and cutting it would rewrite the cached prefix from its first byte. The contract note goes
    last, because without it a run served with no grammar cannot write a valid action.
    """
    ceiling = window_ceiling_tokens(context_tokens, max_output_tokens)
    if ceiling <= 0:
        # The output reservation alone fills the window. Trimming to nothing would destroy the
        # context, so the misconfigured request is left to fail loudly at the endpoint.
        return None
    before = estimate_input_tokens(messages)
    if before <= ceiling:
        return None
    # Largest first, so the fewest messages are touched. Tiny ones are not worth cutting.
    sizes = {i: len(messages[i]["content"].encode("utf-8")) for i in range(1, len(messages))}
    order = sorted((i for i, size in sizes.items() if size > _CLAMP_MIN_BODY),
                   key=lambda i: (contractnote.is_contract(messages[i]), -sizes[i]))
    trimmed = 0
    for i in order:
        if estimate_input_tokens(messages) <= ceiling:
            break
        body = messages[i]["content"]
        overflow = estimate_input_tokens(messages) - int(ceiling)
        target = max(0, estimate_input_tokens([messages[i]]) - overflow)
        keep = _longest_fitting_prefix(messages[i], target)
        if keep >= len(body):
            continue
        messages[i]["content"] = _clamped(body, keep)
        trimmed += 1
    after = estimate_input_tokens(messages)
    if not trimmed:
        return None
    return {"clamped_messages": trimmed, "before_estimated_tokens": before,
            "after_estimated_tokens": after,
            "ceiling_tokens": int(ceiling)}


def _clamped(body: str, keep: int) -> str:
    """The body's first `keep` characters and the marker naming how much went."""
    return body[:keep] + _CLAMP_MARKER.format(n=len(body) - keep)


def _longest_fitting_prefix(message: dict, target_tokens: int) -> int:
    """How many characters of this message's body to keep for it to cost at most
    `target_tokens`, marker included; never fewer than the clamp floor.
    """
    body = message["content"]
    low = len(body.encode("utf-8")[:_CLAMP_MIN_BODY].decode("utf-8", errors="ignore"))
    high = len(body)
    while low < high:
        mid = (low + high + 1) // 2
        if estimate_input_tokens([{**message, "content": _clamped(body, mid)}]) <= target_tokens:
            low = mid
        else:
            high = mid - 1
    return low
