"""An endpoint that refuses media: every attached file becomes its description and the turn is
retried, while an ordinary endpoint error still propagates. And how a message's attachments get as
far as the prompt and the transcript."""

from __future__ import annotations

from helpers import run_context, server_config
from rsched.core.paths import atomic_write_json
from rsched.endpoints.base import EndpointError
from rsched.engine.files import mediaops
from rsched.engine.files.mediafallback import apply_media_fallback
from rsched.engine.loop import feeds
from rsched.engine.loop.loop import EngineLoop
from rsched.messages import inbox
from rsched.runs.transcript import read_events


def _media_loop(make_routine, tmp_path):
    d = make_routine(slug="mm")
    ctx = run_context(d, "20260714-070000", server=server_config(routines_home=d.parent))
    return EngineLoop(ctx, "## Run flow", "instr")


def test_inject_user_message_event_carries_attachments(make_routine, tmp_path, monkeypatch):
    """The `user_injection` event records the attachments, which the console renders inline from
    it; a message without any keeps the payload lean."""
    monkeypatch.setattr(mediaops, "media_from_paths", lambda _ctx, _rels: [])
    loop = _media_loop(make_routine, tmp_path)
    feeds.inject_user_message(loop, {"text": "see the screenshot",
                                     "attachments": ["attachments/shot.png"]})
    feeds.inject_user_message(loop, {"text": "plain", "attachments": []})
    events, _off = read_events(loop.ctx.run_dir / "transcript.jsonl")
    evs = [e for e in events if e["type"] == "user_injection"]
    assert evs[0]["payload"]["attachments"] == ["attachments/shot.png"]
    assert "attachments" not in evs[1]["payload"]


def test_apply_media_fallback(make_routine, tmp_path, monkeypatch):
    monkeypatch.setattr(mediaops, "vision_describe", lambda ctx, _ab, _pr: "DESCRIBED")
    loop = _media_loop(make_routine, tmp_path)
    loop.messages = [{"role": "user", "content": "OBS",
                      "media": [{"path": str(tmp_path / "x.png"), "media_type": "image/png"}]}]
    assert apply_media_fallback(loop, EndpointError("nope")) is True
    assert "media" not in loop.messages[-1]
    assert "DESCRIBED" in loop.messages[-1]["content"]
    # a tail with no media → False: a genuine endpoint error must propagate
    loop.messages = [{"role": "user", "content": "plain"}]
    assert apply_media_fallback(loop, EndpointError("x")) is False


def test_apply_media_fallback_converts_every_message_not_just_the_tail(
        make_routine, tmp_path, monkeypatch):
    """An image viewed several turns ago is still in the conversation, so to a model that sees none
    it is as fatal as one in the last message."""
    monkeypatch.setattr(mediaops, "vision_describe", lambda ctx, _ab, _pr: "DESCRIBED")
    loop = _media_loop(make_routine, tmp_path)
    loop.messages = [
        {"role": "user", "content": "OBS",
         "media": [{"path": str(tmp_path / "x.png"), "media_type": "image/png"}]},
        {"role": "assistant", "content": "{}"},
        {"role": "user", "content": "and now do this"},       # the tail carries no media
    ]
    assert apply_media_fallback(loop, EndpointError("does not support image inputs")) is True
    assert all("media" not in m for m in loop.messages)
    assert "DESCRIBED" in loop.messages[0]["content"]


def test_the_media_fallback_keeps_the_limit_the_provider_named(
        make_routine, tmp_path, monkeypatch):
    """The provider's refusal is recorded far enough to say which bound it refused on (F623)."""
    monkeypatch.setattr(mediaops, "vision_describe", lambda ctx, _ab, _pr: "DESCRIBED")
    loop = _media_loop(make_routine, tmp_path)
    loop.messages = [{"role": "user", "content": "OBS",
                      "media": [{"path": str(tmp_path / "x.png"), "media_type": "image/png"}]}]
    real_400 = (
        "Error code: 400 - {'type': 'error', 'error': {'type': 'invalid_request_error', "
        "'message': 'messages.696.content.2.image.source.base64.data: At least one of the "
        "image dimensions exceed max allowed size for many-image requests: 2000 pixels'}}")
    assert apply_media_fallback(loop, EndpointError(real_400)) is True

    events, _off = read_events(loop.ctx.run_dir / "transcript.jsonl")
    message = next(e["payload"]["message"] for e in events
                   if e["type"] == "error" and e["payload"].get("where") == "media")
    assert "exceed max allowed size" in message, (
        f"the provider's own diagnosis was truncated away: {message}")
    assert "2000 pixels" in message, (
        f"the LIMIT the provider refused on is what a reader needs: {message}")


def test_drain_messages_carries_attachments(tmp_path):
    d = tmp_path / "r"
    (d / "inbox").mkdir(parents=True)
    atomic_write_json(d / "inbox" / "msg-1.json",
                      {"text": "hi", "attachments": ["attachments/a.png"]})
    atomic_write_json(d / "inbox" / "msg-2.json", {"text": "yo"})
    assert inbox.drain_messages(d, tmp_path / "consumed") == [
        {"text": "hi", "via": "", "attachments": ["attachments/a.png"]},
        {"text": "yo", "via": "", "attachments": []}]
