"""A message's `media` list as OpenAI-compatible content PARTS, one part shape per modality:

* image → `image_url` with a base64 data URI
* pdf   → `file` / `file_data` with a base64 data URI
* audio → `input_audio` with raw base64 `data` and a bare `format` word, never a data URI
* video → `video_url` with a base64 data URI, mirroring `image_url`

Whether a file reaches a provider at all is `supports_media`'s decision, made earlier.
"""

from __future__ import annotations

from pathlib import Path

from rsched.endpoints.base import Message
from rsched.endpoints.media_types import attachment_b64, modality_of, unavailable_note

#: mime → the bare `format` word OpenAI's `input_audio` part wants — explicit, because it is not
#: always the subtype (audio/mpeg is "mp3") and the API rejects an unknown word.
AUDIO_FORMATS: dict[str, str] = {
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
    "audio/vnd.wave": "wav",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/mp4": "mp4",
    "audio/ogg": "ogg",
    "audio/flac": "flac",
    "audio/webm": "webm",
}


def audio_format(mime: str) -> str:
    """The `format` word for an audio mime — the mapped one, else the subtype as a last resort."""
    return AUDIO_FORMATS.get(mime) or mime.split("/", 1)[-1]


def media_part(item: dict, b64: str) -> dict:
    """ONE media entry (already read) as the content part its modality takes on this wire."""
    mime = item["media_type"]
    modality = modality_of(mime)
    if modality == "pdf":
        return {"type": "file", "file": {"filename": Path(item["path"]).name,
                                         "file_data": f"data:{mime};base64,{b64}"}}
    if modality == "audio":
        return {"type": "input_audio", "input_audio": {"data": b64, "format": audio_format(mime)}}
    if modality == "video":
        return {"type": "video_url", "video_url": {"url": f"data:{mime};base64,{b64}"}}
    return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}}


def content_parts(content: str, media: list[dict]) -> list[dict]:
    """A message's text and `media` list as content parts: the text first, then one part per
    file.
    """
    parts: list[dict] = [{"type": "text", "text": content}] if content else []
    for item in media:
        try:
            b64 = attachment_b64(item)
        except OSError as exc:
            parts.append({"type": "text", "text": unavailable_note(item, exc)})
            continue
        parts.append(media_part(item, b64))
    return parts


def render_media(messages: list[Message]) -> list[Message]:
    """`messages` with each `media` list rendered into content-array form and the engine-side
    key dropped; a text-only message keeps its plain string content.
    """
    return [{"role": m["role"], "content": content_parts(m.get("content", ""), m["media"])}
            if m.get("media") else {"role": m["role"], "content": m["content"]}
            for m in messages]
