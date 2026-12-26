# /// script
# dependencies = ["httpx"]
# ///
"""vision — see images/PDFs for a text-only model: forward them + a question to a cloud vision model.

usage: gu vision FILE_OR_URL [FILE_OR_URL ...] --prompt TEXT [--task describe|ocr|chart|ui|pdf] [--model ID] [--max-tokens N] [--json]
calls: (none)
tags: image, pdf, multimodal, vision
secrets: OPENROUTER_VISION_KEY
net: outbound
fs: roots

Compensates for a non-multimodal main model: pass local image files (png/jpeg/webp/gif) or
https URLs plus a prompt; the answer comes back as text. --task picks the best model for the
job (each is strong at different things — see TASKS below); --model overrides it with any
OpenRouter vision model id. PDFs go through --task pdf (native file input, billed as tokens).
Free-tier models are rate-limited (~50 req/day); on HTTP 429 the util retries once on the
task's paid fallback. Needs OPENROUTER_VISION_KEY in Secrets — a deliberately separate key
from the endpoints' OPENROUTER_API_KEY (which is stripped from util environments so utils
can't silently bill the orchestrator's key). Every request fits inside the deadline the call was
given (RSCHED_UTIL_TIMEOUT_S), fallback included, so a failure is reported rather than cut off.
An answer without text is a failure too (exit 1, naming the finish_reason), never an empty result:
a reasoning model cut off at --max-tokens leaves its answer in `reasoning`, which is returned.
--selftest is offline."""

from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

API_URL = "https://openrouter.ai/api/v1/chat/completions"
KEY_VAR = "OPENROUTER_VISION_KEY"
MAX_FILE_MB = 20  # request-payload sanity cap per file, before base64 (+33%)
#: One request's own cap — and, for a call made by hand (no deadline exported), the budget of
#: each of the two requests a rate-limited primary can cost.
REQUEST_TIMEOUT_S = 180
#: What is kept back from the call's deadline: room to print why it failed before the scheduler
#: ends the util.
REPORT_MARGIN_S = 10

#: task → (primary model, the fallback asked when the primary is rate-limited). The free model
#: reads text, charts and screens best but is rate-limited, so its fallbacks are paid; `pdf`
#: names one model twice, which means no fallback.
TASKS = {
    "describe": ("qwen/qwen3.6-35b-a3b", "qwen/qwen3-vl-30b-a3b-instruct"),
    "ocr": ("nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
            "qwen/qwen3-vl-235b-a22b-instruct"),
    "chart": ("nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free", "qwen/qwen3.6-35b-a3b"),
    "ui": ("nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free", "qwen/qwen3.6-35b-a3b"),
    "pdf": ("google/gemini-3.1-flash-lite", "google/gemini-3.1-flash-lite"),
}
IMAGE_MIMES = {"image/png", "image/jpeg", "image/webp", "image/gif"}


class RateLimited(RuntimeError):
    """The model refused for now (HTTP 429): the one failure the fallback is asked after."""


def models_for(task: str, override: str | None = None) -> tuple[str, str]:
    """(primary, fallback) for a task; an explicit --model is used for both (no fallback)."""
    if override:
        return override, override
    if task not in TASKS:
        raise ValueError(f"unknown task {task!r} (one of {', '.join(TASKS)})")
    return TASKS[task]


def _is_url(source: str) -> bool:
    return source.startswith(("http://", "https://"))


def is_pdf(source: str) -> bool:
    """Whether an input is a PDF, by its name: a URL's query and fragment are not part of it."""
    return (urlsplit(source).path if _is_url(source) else source).lower().endswith(".pdf")


def _file_part(filename: str, file_data: str) -> dict[str, Any]:
    return {"type": "file", "file": {"filename": filename, "file_data": file_data}}


def part_for(source: str, data: bytes | None = None) -> dict[str, Any]:
    """One input as a content part, a `file` for a PDF and an `image_url` otherwise. A URL is
    passed on for the provider to fetch; a local file (or `data`, standing in for its bytes) is
    embedded in base64.
    """
    if _is_url(source):
        if is_pdf(source):
            return _file_part(Path(urlsplit(source).path).name, source)
        return {"type": "image_url", "image_url": {"url": source}}
    path = Path(source)
    if data is None:
        if not path.is_file():
            raise ValueError(f"not a file: {source}")
        if path.stat().st_size > MAX_FILE_MB * 1024 * 1024:
            raise ValueError(f"{source}: over {MAX_FILE_MB} MB — downscale it first")
        data = path.read_bytes()
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    b64 = base64.b64encode(data).decode("ascii")
    if mime == "application/pdf":
        return _file_part(path.name, f"data:{mime};base64,{b64}")
    if mime not in IMAGE_MIMES:
        raise ValueError(f"{source}: unsupported type {mime} (png/jpeg/webp/gif/pdf)")
    return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}}


def build_body(model: str, prompt: str, parts: list[dict[str, Any]],
               max_tokens: int) -> dict[str, Any]:
    """The chat request: the text part first, then the attachments, the order documented."""
    return {"model": model,
            "messages": [{"role": "user",
                          "content": [{"type": "text", "text": prompt}, *parts]}],
            "max_tokens": max_tokens}


def ask(model: str, prompt: str, parts: list[dict[str, Any]], key: str, max_tokens: int,
        timeout: float) -> dict[str, Any]:
    """One model's answer and what it cost in tokens. Raises `RateLimited` on HTTP 429."""
    import httpx     # here, so --selftest needs no third-party package

    resp = httpx.post(API_URL, json=build_body(model, prompt, parts, max_tokens),
                      headers={"Authorization": f"Bearer {key}"}, timeout=timeout)
    if resp.status_code != 200:
        failure = RateLimited if resp.status_code == 429 else RuntimeError
        raise failure(f"HTTP {resp.status_code} from {model}: {resp.text[:300]}")
    return read_answer(model, resp.json())


def read_answer(model: str, data: dict[str, Any]) -> dict[str, Any]:
    """The provider's reply as {model, text, usage}. `text` is never empty: an answer that did
    not arrive raises, so a caller cannot take it for "nothing to see"."""
    try:
        choice = data["choices"][0]
        message = choice["message"]
        text = (message.get("content") or "").strip()
    except (KeyError, IndexError, TypeError, AttributeError) as exc:
        raise RuntimeError(
            f"malformed response from {model}: {json.dumps(data)[:300]}") from exc
    usage = data.get("usage") or {}
    out_tokens = usage.get("completion_tokens", 0)
    if not text:
        text = _from_reasoning(model, message)
    if not text:
        finish = choice.get("finish_reason") or choice.get("native_finish_reason") or "?"
        raise RuntimeError(
            f"{model} returned NO text while billing {out_tokens} completion tokens "
            f"(finish_reason={finish!r}). The answer was lost, not empty. "
            "If finish_reason is 'length' the reply hit --max-tokens: raise it "
            "(--max-tokens 4096) or pick a non-reasoning model with --model.")
    return {"model": model, "text": text,
            "usage": {"in": usage.get("prompt_tokens", 0), "out": out_tokens}}


def _from_reasoning(model: str, message: dict[str, Any]) -> str:
    """What a reasoning model wrote before the token cap ended it, "" when it wrote nothing."""
    for name in ("reasoning", "reasoning_content"):
        said = message.get(name)
        if isinstance(said, str) and said.strip():
            print(f"note: {model} returned its answer in `{name}` rather than `content` "
                  "(a reasoning model truncated at the token cap) — forwarding it",
                  file=sys.stderr)
            return said.strip()
    return ""


def deadline_s() -> float:
    """Seconds this whole call may spend asking: the scheduler's deadline for it
    (RSCHED_UTIL_TIMEOUT_S) less the reporting margin, so a primary and its fallback together
    still end before the scheduler ends the call. A call made by hand has no deadline, only
    each request's own cap.
    """
    try:
        budget = int(os.environ.get("RSCHED_UTIL_TIMEOUT_S", ""))
    except ValueError:
        budget = 0
    if budget <= 0:
        return 2.0 * REQUEST_TIMEOUT_S
    return float(max(budget - REPORT_MARGIN_S, 5))


def _left(end: float) -> float:
    """One request's timeout: its own cap, or whatever the call has left when that is less."""
    return max(min(float(REQUEST_TIMEOUT_S), end - time.monotonic()), 1.0)


def run(sources: list[str], prompt: str, task: str, override: str | None,
        max_tokens: int) -> dict[str, Any]:
    """Ask the task's model about the inputs, and its fallback when that one is rate-limited."""
    key = os.environ.get(KEY_VAR, "").strip()
    if not key:
        raise RuntimeError(f"{KEY_VAR} is not set — add an OpenRouter key under that name "
                           "in Settings → Secrets (kept separate from the endpoints' key "
                           "on purpose: util billing is opt-in)")
    if any(is_pdf(s) for s in sources):
        task = "pdf"   # PDFs need a file-input model regardless of the asked task
    primary, fallback = models_for(task, override)
    parts = [part_for(s) for s in sources]
    end = time.monotonic() + deadline_s()
    try:
        return ask(primary, prompt, parts, key, max_tokens, timeout=_left(end))
    except RateLimited:
        if fallback == primary:
            raise
        print(f"note: {primary} is rate-limited — retrying on {fallback}", file=sys.stderr)
        return ask(fallback, prompt, parts, key, max_tokens, timeout=_left(end))


def selftest() -> int:
    """What runs either side of the network: the model, the parts, the body and the reply."""
    assert models_for("ocr") == TASKS["ocr"]
    assert models_for("ocr", "my/model") == ("my/model", "my/model")
    image = part_for("shot.png", data=b"png")
    assert image == {"type": "image_url", "image_url": {"url": "data:image/png;base64,cG5n"}}
    assert part_for("doc.pdf", data=b"%PDF")["type"] == "file"
    content = build_body("m/x", "what is this?", [image], 512)["messages"][0]["content"]
    assert content == [{"type": "text", "text": "what is this?"}, image]

    def reply(**message: str) -> dict[str, Any]:
        return {"choices": [{"message": {"content": "", **message}, "finish_reason": "length"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2048}}

    assert read_answer("m/x", reply(content=" a cat ")) == {
        "model": "m/x", "text": "a cat", "usage": {"in": 10, "out": 2048}}
    assert read_answer("m/x", reply(reasoning="a blue square"))["text"] == "a blue square"
    try:
        read_answer("m/x", reply())
    except RuntimeError as exc:
        assert "NO text while billing 2048" in str(exc), exc
        assert "'length'" in str(exc), exc
    else:
        raise AssertionError("an empty answer must be a failure")
    print("selftest: ok", file=sys.stderr)
    return 0


def main() -> int:
    p = argparse.ArgumentParser(
        prog="gu vision",
        description="Forward images/PDFs + a question to a cloud vision model (OpenRouter).")
    p.add_argument("sources", nargs="*", metavar="FILE_OR_URL",
                   help="image files, https image URLs, or PDF files")
    p.add_argument("--prompt", default="", help="what to ask about the input(s)")
    p.add_argument("--task", default="describe", choices=sorted(TASKS),
                   help="picks the model: describe=general VQA/captioning, ocr=read text, "
                        "chart=figures/tables, ui=screenshots, pdf=documents (default: describe)")
    p.add_argument("--model", default=None, help="override with any OpenRouter vision model id")
    p.add_argument("--max-tokens", type=int, default=2048, help="answer budget (default 2048)")
    p.add_argument("--json", action="store_true", help="structured JSON on stdout")
    p.add_argument("--selftest", action="store_true")
    args = p.parse_args()
    if args.selftest:
        return selftest()
    if not args.sources:
        p.error("provide at least one image/PDF path or URL")
    if not args.prompt.strip():
        p.error("provide --prompt (what should the model look for?)")
    try:
        result = run(args.sources, args.prompt.strip(), args.task, args.model, args.max_tokens)
    except Exception as exc:     # network, file or key: a line, not a traceback
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(result["text"])
        print(f"[{result['model']} · {result['usage']['in']} in / "
              f"{result['usage']['out']} out tok]", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
