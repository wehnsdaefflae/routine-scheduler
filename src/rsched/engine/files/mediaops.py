"""`view_image` — a run SEEING or HEARING a file, natively or through the vision util.

A model configured for the modality is handed the bytes, within the native size bound; for a
picture or PDF anything else gets the vision util's description. Audio and video have no such
fallback, so a run that cannot take them natively is told which bound it met. Which types may be
handed over at all is `endpoints/media_types.py`'s allowlist.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from rsched.endpoints.media_types import (
    NATIVE_MEDIA_LIMIT_NOTE,
    guess_media_type,
    modality_of,
    model_modalities,
    oversize_reason,
    read_media_b64,
)
from rsched.engine.actions.exec_env import _extra_secrets
from rsched.engine.asks.exposure import declined_secrets, withheld_for_util
from rsched.engine.loop.run_context import RunContext, resolve_action_path, work_dir
from rsched.engine.observations.truncation import truncate
from rsched.execution import utils_run
from rsched.sandbox import sandbox
from rsched.utils import library

from . import seals

VISION_UTIL = "vision"
VIEW_DEFAULT_PROMPT = ("Describe this file in full detail — transcribe any text verbatim and "
                       "note structure, data, and notable visual elements.")


def vision_describe(ctx: RunContext, abspath: str, prompt: str) -> str:
    """The vision util's text for one file, or an `error: …` string. The util bills its own key,
    outside the run's usage.

    The call is the ENGINE's, so no exposure ask precedes it, but its environment is the run's:
    the routine's scoped key shadows the central one and a not-granted optional secret is
    withheld. A DECLINED secret REFUSES the call (D213) — the engine refuses for calls IT chose
    and withholds for calls the RUN chose (`exposure.withheld_for_util`), so a decline never
    silently degrades work the run did not ask for.
    """
    home = ctx.server.libraries_home
    if not library.exists(home, VISION_UTIL):
        return "error: the `vision` util is not installed, so this file cannot be described"
    if declined := declined_secrets(ctx, VISION_UTIL):
        # a decline enumerates nothing: the count, never the names it protected
        return (f"error: the user declined exposing {len(declined)} secret"
                f"{'s' if len(declined) != 1 else ''} the vision fallback needs to this "
                "routine, so this file cannot be described here. The engine chose this call, "
                "so it is refused rather than run without the credential — a util the run "
                "calls itself runs with the declined secret withheld instead. The mapping is "
                "editable on the routine page (secret exposure)")
    args = [abspath, "--prompt", prompt or VIEW_DEFAULT_PROMPT, "--json"]
    code, out, err = utils_run.run_util(
        home, VISION_UTIL, args, timeout=utils_run.UTIL_DEFAULT_TIMEOUT_S,
        policy=sandbox.policy_for_ctx(ctx), extra_secrets=_extra_secrets(ctx),
        withhold_secrets=withheld_for_util(ctx, VISION_UTIL).names,
        cwd=work_dir(ctx), aborted=ctx.aborted)
    if code != 0:
        return f"error: vision util failed (exit {code}): {(err or out or '').strip()[:800]}"
    try:
        return json.loads(out).get("text") or out
    except (json.JSONDecodeError, AttributeError):
        return out


def _view_via_vision(rel_path: str, abspath: str, prompt: str, ctx: RunContext) -> dict:
    text = vision_describe(ctx, abspath, prompt)
    if text.startswith("error:"):
        return {"path": rel_path, "via": "vision-util", "error": text[len("error:"):].strip()}
    text, truncated = truncate(text)
    return {"path": rel_path, "via": "vision-util", "text": text, "truncated": truncated}


def _resolve_for_view(ctx: RunContext, rel_path: str) -> tuple[Path | None, str]:
    """`(path, "")` for a file this run may view, or `(None, why not)`."""
    try:
        path = resolve_action_path(ctx, rel_path)
        if err := seals.read_gate(ctx, path):
            return None, err
        if not path.is_file():
            return None, ("file does not exist — read_file its parent directory (a directory "
                          "reads as its listing) to see what is actually there")
    except OSError as exc:
        return None, str(exc)
    return path, ""


def _timebased_refusal(rel_path: str, mime: str, *, carried: bool,
                       too_big: str | None) -> dict | None:
    """The observation for an AUDIO or VIDEO file that cannot ride natively — or None. It names
    which of the two fixable causes happened: the modality is not carried, or the file is over
    the native cap.
    """
    modality = modality_of(mime)
    if modality not in ("audio", "video"):
        return None
    if not carried:
        return {"path": rel_path,
                "error": f"this run's model is not configured for {modality} input ({mime}) — "
                         f"turn the modality on for the model in the catalog and use an "
                         f"endpoint whose wire carries it, or transcribe/extract the file "
                         f"first (the `deepgram` or `video-extract` util). "
                         f"{NATIVE_MEDIA_LIMIT_NOTE}"}
    if too_big:
        return {"path": rel_path,
                "error": f"too large to attach natively: {too_big}"}
    return None


def _view_one(rel_path: str, prompt: str, endpoint, ctx: RunContext, bits: dict) -> dict:
    """One file's entry: its bytes for the endpoint when the main model carries the modality and
    the file is within the native cap, else the vision util's text. `bits` is that model's
    `media_types.model_modalities`.
    """
    path, gate_error = _resolve_for_view(ctx, rel_path)
    if path is None:
        return {"path": rel_path, "error": gate_error}
    mime = guess_media_type(path)
    if mime is None:
        return {"path": rel_path,
                "error": "not a media type a model can be shown (png/jpeg/webp/gif/pdf, or "
                         "audio/video on a model configured for it) — read text files with "
                         "read_file instead"}
    ctx.seen_paths.add(str(path))   # viewed = seen: grounds a later overwrite of this file
    too_big = oversize_reason(path, mime) if endpoint is not None else None
    carried = endpoint is not None and endpoint.supports_media(mime, **bits)
    if refusal := _timebased_refusal(rel_path, mime, carried=carried, too_big=too_big):
        return refusal
    if not carried:
        return _view_via_vision(rel_path, str(path), prompt, ctx)
    if too_big:
        # the reason rides along: downscaling the file is what the run can do about it
        return {**_view_via_vision(rel_path, str(path), prompt, ctx), "oversize": too_big}
    # Capture the BYTES now, not just the path: the entry is re-sent on every later turn, and a
    # file rewritten or removed since would break an attachment already promised.
    try:
        data = read_media_b64(path)
    except OSError as exc:
        return {"path": rel_path, "error": f"could not be read: {exc}"}
    return {"path": rel_path, "media_type": mime, "native": True, "abspath": str(path),
            "b64": data}


def without_bytes(obs: dict) -> dict:
    """The observation as the TRANSCRIPT keeps it: every `media` entry minus its `b64`. Nothing
    reads the bytes back, and kept they would push a transcript past what read_file opens.
    """
    media = obs.get("media")
    if not media:
        return obs
    return {**obs, "media": [{k: v for k, v in item.items() if k != "b64"} for item in media]}


def _main_model(ctx: RunContext) -> tuple[Any, Any]:
    """The run's main `(endpoint, model ref)`, or `(None, None)` when it cannot be resolved: a
    run without a known model must never be told it can see a file.
    """
    try:
        return ctx.registry.for_model("main", ctx.routine.models, ctx.routine.efforts)
    except Exception:
        return None, None


def natively_viewable(ctx: RunContext, rel: str) -> tuple[str, str] | None:
    """`(abspath, media_type)` if THIS run's main model can be shown `rel` directly, else None:
    a multimodal model whose endpoint carries the type, and an existing file within the native
    size cap.
    """
    endpoint, ref = _main_model(ctx)
    if ref is None or not ref.multimodal:
        return None            # the common text-only case, answered before touching the disk
    try:
        path = resolve_action_path(ctx, rel)
    except (OSError, ValueError):
        return None
    mime = guess_media_type(path)
    if not mime or not path.is_file() or oversize_reason(path, mime) is not None:
        return None
    if not endpoint.supports_media(mime, **model_modalities(ref)):
        return None
    return str(path), mime


def media_from_paths(ctx: RunContext, rels: list[str]) -> list[dict]:
    """`media` entries (path + media_type) for the attachments among `rels` the main model can be
    shown natively. The rest are skipped: the model can still `view_image` them.
    """
    seen = (natively_viewable(ctx, str(rel)) for rel in rels)
    return [{"path": s[0], "media_type": s[1]} for s in seen if s is not None]


def do_view_image(action: dict, ctx: RunContext) -> dict:
    """View `path` or `paths`, gated like a read. A natively shown file rides the observation's
    message as a `media` block; the others answer in text.
    """
    prompt = str(action.get("prompt") or "")
    endpoint, ref = _main_model(ctx)
    bits = model_modalities(ref)
    raw = action.get("paths") or ([action["path"]] if action.get("path") else [])
    files = [_view_one(str(p), prompt, endpoint, ctx, bits) for p in raw]
    media = [{"path": f.pop("abspath"), "media_type": f["media_type"],
              "b64": f.pop("b64")}
             for f in files if f.get("native")]
    obs = {"kind": "view_image", "files": files}
    if media:
        obs["media"] = media
    return obs
