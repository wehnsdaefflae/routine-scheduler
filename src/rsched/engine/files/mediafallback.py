"""The MEDIA fallback — attached images become vision-util TEXT for a model that cannot see them.

`media_preflight` converts before a request whose serving model is known not to be multimodal;
`apply_media_fallback` converts after a provider refused the images, so the retry is text-only.
Both rewrite the message list, one of the few sanctioned breaks of the prompt-caching contract,
and leave the same transcript record.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from rsched.endpoints.base import EndpointError

from . import mediaops

#: How much of the PROVIDER'S refusal the error event keeps: enough to name the limit it hit.
MEDIA_ERROR_CHARS = 1200
#: How much of each description the transcript record keeps, and of how many messages.
_DESCRIPTION_CHARS = 2000
_DESCRIPTIONS_KEPT = 3


def _convert_media_to_text(loop, said: Callable[[str], str]) -> bool:
    """Replace the media of EVERY message by vision-util text and record it; False when no
    message carries any. Every message, not just the last: an image anywhere in the prompt is
    refused by a model that cannot see one.

    `said` words the record from what was converted. The record is an `error` event with
    `where: "media"`, which no friction counter reads as a failure.
    """
    converted = [msg for msg in loop.messages if msg.get("media")]
    if not converted:
        return False
    files = 0
    for msg in converted:
        notes = [f"[{Path(item['path']).name}: this run's model could not display it — "
                 f"description from the vision util]\n"
                 f"{mediaops.vision_describe(loop.ctx, item['path'], '')}"
                 for item in msg["media"]]
        del msg["media"]
        msg["content"] += "\n\n" + "\n\n".join(notes)
        files += len(notes)
    loop.ctx.transcript.event("error", {
        "where": "media", "message": said(f"{files} file(s) in {len(converted)} message(s)"),
        "descriptions": [m["content"][-_DESCRIPTION_CHARS:]
                         for m in converted[-_DESCRIPTIONS_KEPT:]]})
    return True


def apply_media_fallback(loop, exc: EndpointError) -> bool:
    """The endpoint failed on a prompt carrying media: convert it, so the retry is text-only.
    False when the prompt carries none — then the failure is a genuine one that must propagate.
    """
    return _convert_media_to_text(
        loop, lambda what: (f"this run's model could not show {what} "
                            f"({str(exc)[:MEDIA_ERROR_CHARS]}); fell back to the vision util"))


def media_preflight(loop, ref) -> bool:
    """Convert the media before `ref` serves the turn, sparing the round-trip a provider would
    spend refusing it. False when `ref` is multimodal or the prompt carries no media.
    """
    return not ref.multimodal and _convert_media_to_text(
        loop, lambda what: (f"{ref.name or ref.model} takes this turn and cannot see an image, "
                            f"so {what} were converted to vision-util text BEFORE the request; "
                            "it is reading a description, and no provider round-trip is spent "
                            "being refused"))
