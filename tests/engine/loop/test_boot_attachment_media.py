"""A file attached to the message that starts a run is in its OPENING context: its path is named
among the messages, and what the model can be shown rides the kickoff as media, so the first
action can act on it."""

from __future__ import annotations

import re
from pathlib import Path

from loop_endpoints import FakeEndpoint, FakeRegistry, fake_loop
from rsched.config import ModelRef
from rsched.endpoints import media_types
from rsched.engine.loop.boot import boot
from rsched.messages import inbox
from rsched.runs.conversations import attachment_note

STATIC = Path(__file__).resolve().parents[3] / "static"


class _SeeingEndpoint(FakeEndpoint):
    """An endpoint that can be shown an image, which is what makes auto-attach possible."""

    def supports_media(self, mime, *, multimodal, audio=False, video=False):
        return media_types.supports_media_type(mime, multimodal=multimodal, pdf=True,
                                               audio=audio, video=video)


class _SeeingRegistry(FakeRegistry):
    """Serves a MULTIMODAL main model — `natively_viewable` answers None for any other."""

    def for_model(self, kind, models, efforts):
        if kind == "tool_call":
            return super().for_model(kind, models, efforts)
        return self.main_ep, ModelRef("main-ep", "main-model", multimodal=True)


def _booted(make_routine, *, rels, text="look at this"):
    """A freshly booted loop whose inbox held one message carrying `rels`, filed the way the
    web layer files it: the attachment block in the text, the rels on the record."""
    loop = fake_loop(make_routine, _SeeingRegistry(_SeeingEndpoint([])), slug="shot")
    routine_dir = loop.ctx.routine.dir
    for rel in rels:
        (routine_dir / rel).parent.mkdir(parents=True, exist_ok=True)
        (routine_dir / rel).write_bytes(b"not-really-a-png-but-the-suffix-decides")
    inbox.file_message(routine_dir, text + attachment_note(rels),
                       source="web-routine-queue",
                       extra={"attachments": rels} if rels else None)
    boot(loop)
    return loop


def _kickoff(loop):
    """The KICKOFF, which is messages[1] — boot may append more after it (the setup-gap engine
    note), so the tail is not it, and a tail assertion would pass without the media ever
    being attached."""
    assert loop.messages[0]["role"] == "system"
    kickoff = loop.messages[1]
    assert kickoff["content"].startswith("Begin run ")
    return kickoff


def test_a_fired_runs_opening_context_names_the_attached_file(make_routine):
    """The PATHS reach turn one, for a file of ANY type: the run can read_file or view_image it
    without first discovering that a file exists at all."""
    rel = "attachments/20261210-091009-screenshot.png"
    loop = _booted(make_routine, rels=[rel])
    system = loop.messages[0]["content"]
    assert "# MESSAGES FROM THE USER (consume now)" in system
    assert rel in system


def test_a_natively_viewable_attachment_is_shown_on_the_kickoff(make_routine):
    """The image itself rides the kickoff, so the first action need not be a view_image."""
    rel = "attachments/20261210-091009-screenshot.png"
    loop = _booted(make_routine, rels=[rel])
    media = _kickoff(loop).get("media") or []
    assert [m["media_type"] for m in media] == ["image/png"]
    assert media[0]["path"].endswith(rel)


def test_what_this_model_cannot_be_shown_is_skipped_not_faked(make_routine):
    """A text file's path travels, but no media entry claims the model can see it — the one
    converter decides, so the kickoff never promises an attachment the wire cannot carry."""
    loop = _booted(make_routine, rels=["attachments/notes.txt", "attachments/shot.png"])
    media = _kickoff(loop).get("media") or []
    assert [m["media_type"] for m in media] == ["image/png"]
    assert "attachments/notes.txt" in loop.messages[0]["content"]


def test_a_message_with_no_attachment_leaves_the_kickoff_clean(make_routine):
    """No attachment, no media key: the opening prompt of an ordinary run is unchanged."""
    loop = _booted(make_routine, rels=[], text="just words")
    assert "media" not in _kickoff(loop)


def test_run_now_imports_the_uploader_it_calls():
    """Run now uploads the picked files before it fires, and a missing import would throw before any
    request is made. The order of the two requests is held in the browser, by
    tests/ui/conversations/test_attachment_picker.py; this is the fast suite's half."""
    src = (STATIC / "views" / "routine" / "page.js").read_text(encoding="utf-8")
    imports = src[:src.index("export async function render")]
    assert re.search(r"^import \{[^}]*\bapiUpload\b[^}]*\} from \"/static/data/api\.js\";", imports,
                     re.MULTILINE)
