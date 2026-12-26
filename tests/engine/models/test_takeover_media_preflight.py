"""A turn handed to a model that cannot see images has its media turned into text BEFORE the request,
so no call is spent on the provider's refusal, and the transcript says why. The model is chosen
without asking whether it can see: otherwise a refused image turn would have no takeover (D315)."""

from __future__ import annotations

from helpers import run_context
from rsched.config import ModelRef
from rsched.endpoints.base import Completion, EndpointError
from rsched.engine.files import mediaops
from rsched.engine.loop.loop import EngineLoop
from rsched.engine.models import serving
from rsched.runs.transcript import read_events
from scripted_run import TS, scripted_server

ANSWER_TEXT = '{"say": "served", "kind": "do_nothing"}'


class _Ep:
    """Keeps the whole message list of every call: what the provider was actually posted."""

    context_tokens = 1_000_000
    multimodal = False

    def __init__(self):
        self.posted: list[list[dict]] = []

    def complete(self, messages, **kw):
        self.posted.append([dict(m) for m in messages])
        return Completion(text=ANSWER_TEXT)


class _Reg:
    """A registry whose uncensored role is `ref`: a model that sees no images, unless one is given."""

    def __init__(self, ep, ref=None):
        self.ep = ep
        self.ref = ref or ModelRef("nano gpt", "glm-unc", name="GLM uncensored")

    def for_uncensored(self, models, efforts):
        return self.ep, self.ref

    def for_model(self, kind, models, efforts):
        raise EndpointError("no model")

    def for_model_chain(self, kind, models, efforts):
        return [(self.ep, ModelRef("x", "y"))]


def _loop_with_an_image(make_routine, registry, tmp_path):
    """A loop whose prompt carries an image, with a takeover window open."""
    d = make_routine(slug="d315")
    loop = EngineLoop(run_context(d, TS, server=scripted_server(d), registry=registry),
                      "## Run flow", "instr")
    loop.messages = [
        {"role": "user", "content": "OBS",
         "media": [{"path": str(tmp_path / "shot.png"), "media_type": "image/png"}]},
        {"role": "assistant", "content": "{}"},
        {"role": "user", "content": "now do the thing"},
    ]
    loop.ctx.takeover_left = 1          # a back-off window is open: the uncensored model serves
    return loop


def test_a_refused_image_turn_posts_no_images_to_the_uncensored_model(
        make_routine, tmp_path, monkeypatch):
    """The description reaches the model and the attachment does not."""
    monkeypatch.setattr(mediaops, "vision_describe", lambda _ctx, _path, _prompt: "DESCRIBED")
    ep = _Ep()
    loop = _loop_with_an_image(make_routine, _Reg(ep), tmp_path)

    turn = serving.serve_turn_head(loop)
    endpoint, ref = turn.endpoint, turn.ref
    assert turn.role == "uncensored" and turn.keeps_episode
    assert ref.multimodal is False

    endpoint.complete(loop.messages, model=ref.model)
    posted = ep.posted[-1]
    assert all("media" not in m for m in posted)
    assert "DESCRIBED" in posted[0]["content"]


def test_the_transcript_records_the_pre_request_conversion(
        make_routine, tmp_path, monkeypatch):
    """The record names the model, says the conversion came first, and keeps the descriptions the
    model then reasons from."""
    monkeypatch.setattr(mediaops, "vision_describe", lambda _ctx, _path, _prompt: "DESCRIBED")
    loop = _loop_with_an_image(make_routine, _Reg(_Ep()), tmp_path)

    serving.serve_turn_head(loop)

    events, _off = read_events(loop.ctx.run_dir / "transcript.jsonl")
    media = [e for e in events
             if e["type"] == "error" and e["payload"].get("where") == "media"]
    assert media, "the conversion left no trace a reader can find"
    payload = media[-1]["payload"]
    assert "GLM uncensored" in payload["message"]
    assert "BEFORE the request" in payload["message"]
    assert any("DESCRIBED" in d for d in payload["descriptions"])


def test_a_conversion_records_its_own_descriptions_only(make_routine, tmp_path, monkeypatch):
    """What this conversion described, told by the messages it converted: a message that merely
    contains the words, or one an earlier conversion already recorded, is not evidence of it."""
    monkeypatch.setattr(mediaops, "vision_describe", lambda _ctx, _path, _prompt: "DESCRIBED")
    loop = _loop_with_an_image(make_routine, _Reg(_Ep()), tmp_path)
    loop.messages.append({"role": "user", "content": "quoting: description from the vision util]"})

    serving.serve_turn_head(loop)

    events, _off = read_events(loop.ctx.run_dir / "transcript.jsonl")
    [payload] = [e["payload"] for e in events if e["payload"].get("where") == "media"]
    assert len(payload["descriptions"]) == 1 and "DESCRIBED" in payload["descriptions"][0]


def test_a_multimodal_takeover_target_keeps_its_media(make_routine, tmp_path, monkeypatch):
    """The conversion turns on the model that serves, not on the takeover, and what was not converted
    is not recorded as converted."""
    monkeypatch.setattr(mediaops, "vision_describe", lambda _ctx, _path, _prompt: "DESCRIBED")
    seeing = ModelRef("nano gpt", "glm-vision", name="GLM vision", multimodal=True)
    loop = _loop_with_an_image(make_routine, _Reg(_Ep(), ref=seeing), tmp_path)

    turn = serving.serve_turn_head(loop)
    assert turn.role == "uncensored" and turn.ref.multimodal is True
    assert loop.messages[0].get("media"), "a model that can see the image must be handed it"
    events, _off = read_events(loop.ctx.run_dir / "transcript.jsonl")
    assert not [e for e in events
                if e["type"] == "error" and e["payload"].get("where") == "media"]
