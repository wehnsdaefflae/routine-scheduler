"""The `view_image` action: a file goes to a model that can see it as media, and to the `vision`
util's description otherwise."""

from __future__ import annotations

import base64
import json

from media_ctx import MediaEndpoint, described, media_ctx, vision_ctx
from rsched.core.actionkinds import KINDS
from rsched.endpoints.wire import anthropic_messages, openai_media
from rsched.engine.actions.schema import kindexamples
from rsched.engine.actions.validate import validate_action
from rsched.engine.files import mediaops
from rsched.engine.observations.files import view_image
from rsched.execution import utils_run


def test_view_image_registered_and_example_valid():
    assert "view_image" in KINDS
    assert validate_action(kindexamples.KIND_EXAMPLES["view_image"]) == []


def test_view_image_path_or_paths():
    assert validate_action({"say": "x", "kind": "view_image", "path": "a.png"}) == []
    assert validate_action({"say": "x", "kind": "view_image", "paths": ["a.png", "b.jpg"]}) == []
    assert any("requires 'path'" in p
               for p in validate_action({"say": "x", "kind": "view_image"}))
    assert any("OR 'paths'" in p for p in validate_action(
        {"say": "x", "kind": "view_image", "path": "a.png", "paths": ["b.png"]}))


def test_view_image_rejects_memory_and_allows_prompt():
    assert any(".memory/" in p for p in validate_action(
        {"say": "x", "kind": "view_image", "path": ".memory/x.png"}))
    assert validate_action({"say": "x", "kind": "view_image", "path": "a.png", "prompt": "w"}) == []


def test_do_view_image_native(tmp_path):
    (tmp_path / "shot.png").write_bytes(b"IMG")
    obs = mediaops.do_view_image({"kind": "view_image", "path": "shot.png"},
                                 media_ctx(tmp_path, MediaEndpoint(True)))
    assert obs["media"] == [{"path": str(tmp_path / "shot.png"), "media_type": "image/png",
                             "b64": base64.b64encode(b"IMG").decode("ascii")}]
    assert obs["files"][0]["native"] is True and "abspath" not in obs["files"][0]
    assert "b64" not in obs["files"][0]        # the bytes ride the media entry, not the file row


def test_native_media_carries_bytes_so_a_later_overwrite_cannot_unshow_it(tmp_path):
    """The media entry stays in the conversation and is rendered again on every later send, so it
    holds the bytes: a path alone would lose the image when the run writes over or removes the
    file."""
    shot = tmp_path / "shot.png"
    shot.write_bytes(b"ORIGINAL")
    obs = mediaops.do_view_image({"kind": "view_image", "path": "shot.png"},
                                 media_ctx(tmp_path, MediaEndpoint(True)))
    media = obs["media"]
    assert media[0]["b64"] == base64.b64encode(b"ORIGINAL").decode("ascii")
    # the run moves on and the path stops holding those bytes — the two real cases
    shot.write_bytes(b"A DIFFERENT RENDER ENTIRELY")
    blocks = anthropic_messages.content_blocks("look", media)
    assert blocks[1]["source"]["data"] == base64.b64encode(b"ORIGINAL").decode("ascii")
    parts = openai_media.content_parts("look", media)
    assert base64.b64encode(b"ORIGINAL").decode("ascii") in parts[1]["image_url"]["url"]
    shot.unlink()
    assert anthropic_messages.content_blocks("look", media)[1]["type"] == "image"
    assert "Attachment unavailable" not in json.dumps(
        openai_media.content_parts("look", media))
    # an entry with NO captured bytes (conversation auto-attach) still reads from disk, and a
    # missing file there still degrades to the honest note rather than crashing the send
    bare = [{"path": str(shot), "media_type": "image/png"}]
    assert "Attachment unavailable" in json.dumps(openai_media.content_parts("look", bare))


def test_failed_view_reads_as_a_failure_and_invites_nothing(tmp_path):
    """The line for a file that could not be shown carries no invitation to describe it, or the
    model describes a picture it never saw."""
    obs = mediaops.do_view_image({"kind": "view_image", "path": "nope.png"},
                                 media_ctx(tmp_path, MediaEndpoint(True)))
    text = view_image(obs)
    assert "NOT SHOWN" in text and "describe nothing from it" in text
    assert "look at it now" not in text


def test_do_view_image_vision_fallback(tmp_path, monkeypatch):
    (tmp_path / "shot.png").write_bytes(b"IMG")
    monkeypatch.setattr(mediaops, "vision_describe", lambda ctx, _ab, _pr: "a red square")
    obs = mediaops.do_view_image({"kind": "view_image", "path": "shot.png", "prompt": "?"},
                                 media_ctx(tmp_path, MediaEndpoint(False)))
    assert "media" not in obs
    assert obs["files"][0]["via"] == "vision-util" and obs["files"][0]["text"] == "a red square"


def test_do_view_image_no_endpoint_uses_vision(tmp_path, monkeypatch):
    (tmp_path / "shot.png").write_bytes(b"IMG")
    monkeypatch.setattr(mediaops, "vision_describe", lambda *a: "described")
    obs = mediaops.do_view_image({"kind": "view_image", "path": "shot.png"}, media_ctx(tmp_path))
    assert obs["files"][0]["via"] == "vision-util"


def test_do_view_image_rejects_non_media(tmp_path):
    (tmp_path / "notes.txt").write_text("hi")
    obs = mediaops.do_view_image({"kind": "view_image", "path": "notes.txt"},
                                 media_ctx(tmp_path, MediaEndpoint(True)))
    assert "not a media type a model can be shown" in obs["files"][0]["error"]


def test_do_view_image_missing_file(tmp_path):
    obs = mediaops.do_view_image({"kind": "view_image", "path": "nope.png"},
                                 media_ctx(tmp_path, MediaEndpoint(True)))
    err = obs["files"][0]["error"]
    # a not-found refusal names the read that shows what IS there, never the bare fact
    assert "does not exist" in err and "read_file its parent directory" in err


def test_do_view_image_oversize_uses_vision(tmp_path, monkeypatch):
    # patched where the one predicate reads it; on `mediaops` it would change nothing
    monkeypatch.setattr("rsched.endpoints.media_types.NATIVE_MEDIA_MAX_BYTES", 4)
    monkeypatch.setattr(mediaops, "vision_describe", lambda *a: "described")
    (tmp_path / "shot.png").write_bytes(b"toolong")
    obs = mediaops.do_view_image({"kind": "view_image", "path": "shot.png"},
                                 media_ctx(tmp_path, MediaEndpoint(True)))
    assert "media" not in obs and obs["files"][0]["via"] == "vision-util"


def test_do_view_image_batched_mixed(tmp_path):
    (tmp_path / "a.png").write_bytes(b"IMG")
    (tmp_path / "b.txt").write_text("hi")
    obs = mediaops.do_view_image({"kind": "view_image", "paths": ["a.png", "b.txt"]},
                                 media_ctx(tmp_path, MediaEndpoint(True)))
    assert obs["media"] == [{"path": str(tmp_path / "a.png"), "media_type": "image/png",
                             "b64": base64.b64encode(b"IMG").decode("ascii")}]
    assert obs["files"][0]["native"] is True
    assert "not a media type a model can be shown" in obs["files"][1]["error"]


def test_vision_describe_parses_and_errors(tmp_path, monkeypatch):
    from rsched.utils import library
    ctx = vision_ctx(tmp_path, monkeypatch)
    monkeypatch.setattr(utils_run, "run_util",
                        lambda home, n, args, timeout=300, policy=None, **_kw:
                        described("hi"))
    assert mediaops.vision_describe(ctx, "/x.png", "?") == "hi"
    monkeypatch.setattr(utils_run, "run_util", lambda *a, **k: (1, "", "boom"))
    assert mediaops.vision_describe(ctx, "/x.png", "?").startswith("error:")
    monkeypatch.setattr(library, "exists", lambda home, n: False)
    assert "not installed" in mediaops.vision_describe(ctx, "/x.png", "?")


def test_the_vision_fallback_runs_with_the_routines_own_secret_standing(tmp_path, monkeypatch):
    """The engine's call asks nothing but is made in the run's environment: a declined key is not
    handed over and only counted in the refusal, an undecided one still runs, and the routine's own
    key shadows the central one."""
    from rsched.secrets import store as secrets

    ctx = vision_ctx(tmp_path, monkeypatch, grants={"secret:VISION_KEY": False})
    secrets.set_secret("VISION_KEY", "central")
    calls: list[dict] = []
    monkeypatch.setattr(utils_run, "run_util", lambda *a, **k: calls.append(k) or described("seen"))
    declined = mediaops.vision_describe(ctx, "/x.png", "?")
    assert declined.startswith("error: the user declined exposing 1 secret the vision")
    assert "VISION_KEY" not in declined and calls == []
    ctx.routine.grants = {}                       # undecided: the engine's call still runs
    assert mediaops.vision_describe(ctx, "/x.png", "?") == "seen"
    secrets.set_routine_secret("seer", "VISION_KEY", "mine")
    assert mediaops.vision_describe(ctx, "/x.png", "?") == "seen"
    assert calls[1]["extra_secrets"]["VISION_KEY"] == "mine"


def test_view_image_native_end_to_end(make_routine, scripted, tmp_path):
    """A scripted run: view_image on a multimodal endpoint → the observation carries media,
    and the loop attaches it to the NEXT completion's tail user message (the model sees it)."""
    from rsched.config import ServerConfig
    from rsched.engine.loop.runtime import run_routine
    from rsched.runs.transcript import read_events
    d = make_routine(slug="mmrun")
    (d / "shot.png").write_bytes(b"IMG")
    ep = scripted([
        {"say": "look", "kind": "view_image", "path": "shot.png"},
        {"say": "done", "kind": "finish", "status": "ok", "summary": "saw the image"},
    ])
    ep.multimodal = True                          # the run's main endpoint is multimodal
    server = ServerConfig()
    server.routines_home = d.parent
    server.libraries_home = tmp_path / "lib"
    status, run_dir = run_routine(d, server, run_ts="20260714-071500")
    assert status == "ok"
    events, _ = read_events(run_dir / "transcript.jsonl")
    view_obs = [e for e in events if e["type"] == "observation"
                and e["payload"].get("kind") == "view_image"]
    assert view_obs and view_obs[0]["payload"]["media"][0]["media_type"] == "image/png"
    assert ep.calls[-1]["messages"][-1].get("media")   # media rode the finish turn's prompt
