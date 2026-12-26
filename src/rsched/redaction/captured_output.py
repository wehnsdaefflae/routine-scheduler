"""The capture seam every util, script and shell call passes: a command's output read under a
cap, with the credentials the command was handed redacted BEFORE any copy of the output exists,
and a loss that stays parseable. The read reaches one longest-value past the cap and the cut
never splits a value, so a secret crossing the cap cannot survive as a prefix in the preview.
"""
from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Self, TextIO

from .marker import REDACT_MIN_CHARS, redaction
from .urlsecret import passwords


class CapturedOutput(str):
    """Captured text that also says whether the capture cut it: `capture_truncated` rides
    beside the content, never inside it.
    """

    __slots__ = ("capture_truncated",)
    capture_truncated: bool

    def __new__(cls, text: str, *, truncated: bool = False) -> Self:
        obj = super().__new__(cls, text)
        obj.capture_truncated = truncated
        return obj


def _secret_pattern(secrets: Mapping[str, str] | None) -> tuple[re.Pattern[str] | None,
                                                               dict[str, str], int]:
    """One regex over every redactable value (longest first, so a value containing another is
    replaced whole), the value → name map its replacement reads, and the longest value's
    length — the read-ahead that keeps a value from straddling the cut. The password of a URL
    counts beside the URL, because a program may print it alone.
    """
    given = secrets or {}
    inside = {p: k for k, v in given.items() for p in passwords(v)}
    by_value = {v: k for v, k in (*inside.items(), *((v, k) for k, v in given.items()))
                if len(v) >= REDACT_MIN_CHARS}
    if not by_value:
        return None, {}, 0
    values = sorted(by_value, key=len, reverse=True)
    return re.compile("|".join(map(re.escape, values))), by_value, len(values[0])


def read_capped(stream: TextIO, limit: int, *, diagnostic: str = "",
                secrets: Mapping[str, str] | None = None) -> CapturedOutput:
    """`stream`'s content with each of `secrets` (name → value) replaced by its marker.

    Output within `limit` comes back unchanged apart from the redaction (and `diagnostic`,
    appended in brackets). Output past it comes back as a JSON envelope no longer than `limit`
    that says so and carries the longest preview that fits.
    """
    pattern, by_value, pad = _secret_pattern(secrets)
    stream.seek(0)
    raw = stream.read(limit + 1 + pad)
    complete = len(raw) < limit + 1 + pad
    if pattern is None:
        text = raw
    else:
        cut = len(raw) if complete else limit + 1
        for m in pattern.finditer(raw):
            if m.start() < cut < m.end():
                cut = m.end()            # never leave a value's head on this side of the cut
        text = pattern.sub(lambda m: redaction(by_value[m.group(0)]), raw[:cut])
    if complete and len(text) <= limit:
        return CapturedOutput(f"{text}\n[{diagnostic}]" if diagnostic and text
                              else diagnostic or text)

    def encode(count: int) -> str:
        return json.dumps({"capture_truncated": True, "complete": False,
                           "capture_limit_chars": limit, "diagnostic": diagnostic,
                           "preview": text[:count]}, ensure_ascii=True, separators=(",", ":"))

    if len(encode(0)) > limit:
        raise ValueError("capture limit too small for truncation metadata")
    low, high = 0, limit
    while low < high:
        mid = (low + high + 1) // 2
        if len(encode(mid)) <= limit:
            low = mid
        else:
            high = mid - 1
    return CapturedOutput(encode(low), truncated=True)
