"""A decision answered with a PHOTOGRAPH reaches the run that asked: the file's path is named in
the digest's ANSWERS block, and what the model can be shown rides the leg as media — the same
split as an attached message (`test_boot_attachment_media.py`), through the same converter."""

from __future__ import annotations

from loop_endpoints import FakeEndpoint, FakeRegistry, fake_loop
from rsched.config import ModelRef
from rsched.endpoints import media_types
from rsched.engine.loop.boot import boot
from rsched.messages import answerfile, questions


class _SeeingEndpoint(FakeEndpoint):
    """An endpoint that can be shown an image, which is what makes the attachment possible."""

    def supports_media(self, mime, *, multimodal, audio=False, video=False):
        return media_types.supports_media_type(mime, multimodal=multimodal, pdf=True,
                                               audio=audio, video=video)


class _SeeingRegistry(FakeRegistry):
    """Serves a MULTIMODAL main model — `natively_viewable` answers None for any other."""

    def for_model(self, kind, models, efforts):
        if kind == "tool_call":
            return super().for_model(kind, models, efforts)
        return self.main_ep, ModelRef("main-ep", "main-model", multimodal=True)


def _booted(make_routine, *, rels, text="the left one"):
    """A freshly booted loop whose inbox held one ANSWER carrying `rels`, filed the way the
    answer route files it: the rels on the answer record, the files under `attachments/`."""
    loop = fake_loop(make_routine, _SeeingRegistry(_SeeingEndpoint([])), slug="askr")
    routine_dir = loop.ctx.routine.dir
    for rel in rels:
        (routine_dir / rel).parent.mkdir(parents=True, exist_ok=True)
        (routine_dir / rel).write_bytes(b"not-really-a-png-but-the-suffix-decides")
    questions.file_question(routine_dir, "q-1", "Which crop?", [], "20260708-070000")
    answerfile.write(routine_dir, "q-1",
                     {"text": text, "source": "web",
                      **({"attachments": rels} if rels else {})})
    boot(loop)
    return loop


def _media(loop):
    """Every media entry on the leg's own messages — the answer's files ride a message of their
    own, after the kickoff, so a `messages[1]` assertion would miss it."""
    return [m for msg in loop.messages for m in msg.get("media") or []]


def test_the_answers_own_file_is_named_in_the_digest(make_routine):
    """The PATH is what a run acts on: `read_file` and `view_image` resolve it, and a path the
    digest never names is a file the run cannot know about."""
    rel = "attachments/20261230-120000-crop.png"
    loop = _booted(make_routine, rels=[rel])
    system = loop.messages[0]["content"]
    assert "ANSWERS received to earlier questions" in system
    assert f"attached: {rel}" in system


def test_the_picture_an_answer_came_with_is_shown_to_the_model(make_routine):
    """The whole point of R4352: "the back and forth with the image names is unbearable". The
    answer's image rides the leg, so the run sees what was answered with."""
    rel = "attachments/20261230-120000-crop.png"
    loop = _booted(make_routine, rels=[rel])
    media = _media(loop)
    assert [m["media_type"] for m in media] == ["image/png"]
    assert media[0]["path"].endswith(rel)


def test_what_this_model_cannot_be_shown_is_skipped_not_faked(make_routine):
    """A text file's path travels in the digest; no media entry claims the model can see it."""
    loop = _booted(make_routine, rels=["attachments/notes.txt", "attachments/crop.png"])
    assert [m["media_type"] for m in _media(loop)] == ["image/png"]
    assert "attached: attachments/notes.txt" in loop.messages[0]["content"]


def test_an_answer_with_no_file_adds_no_media_message(make_routine):
    """An ordinary answered decision composes exactly the prompt it did before."""
    loop = _booted(make_routine, rels=[])
    assert _media(loop) == []
    assert not [m for m in loop.messages
                if "THE FILES THAT CAME WITH THE ANSWERS" in str(m.get("content") or "")]
