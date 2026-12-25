"""A run fired from the routine page with a file picked beside its brief must have that file in
its OPENING context, not turns later: the paths ride the MESSAGES section (the `[attached files]`
block the web layer appends to the message text) and the natively-viewable ones ride the kickoff
as media, so the first action can act on the file or needs none at all. The engine half is
boot.attach_first_message_media, which serves both doors — the conversation's pending-media file
and the boot-drained inbox messages' own rels — through the one converter
mediaops.media_from_paths, exactly as the mid-run twin feeds.inject_user_message does. The
upstream half is the routine page itself: Run now carries a brief only, so the files picked beside
it are filed through the multipart messages endpoint BEFORE the run is fired, or they never reach
disk in time — that half is proven in the browser, in tests/ui/conversations/test_attachment_picker.py, which
reads the order of the two POSTs off the wire; what is left here is a one-line import guard. No
network."""

from __future__ import annotations

import re
from pathlib import Path

from loop_endpoints import _FakeEndpoint, _FakeRegistry, _loop
from rsched.config import ModelRef
from rsched.endpoints import media_types
from rsched.engine.loop.boot import boot
from rsched.messages import inbox
from rsched.runs.conversations import attachment_note

STATIC = Path(__file__).resolve().parents[3] / "static"


class _SeeingEndpoint(_FakeEndpoint):
    """An endpoint that can be shown an image, which is what makes auto-attach possible."""

    def supports_media(self, mime, *, multimodal, audio=False, video=False):
        return media_types.supports_media_type(mime, multimodal=multimodal, pdf=True,
                                               audio=audio, video=video)


class _SeeingRegistry(_FakeRegistry):
    """Serves a MULTIMODAL main model — `natively_viewable` answers None for any other."""

    def for_model(self, kind, models, efforts):
        if kind == "tool_call":
            return super().for_model(kind, models, efforts)
        return self.main_ep, ModelRef("main-ep", "main-model", multimodal=True)


def _booted(make_routine, *, rels, text="look at this"):
    """A freshly booted loop whose inbox held one message carrying `rels`, filed the way the
    web layer files it: the attachment block in the text, the rels on the record."""
    loop = _loop(make_routine, _SeeingRegistry(_SeeingEndpoint([])), slug="shot")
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
    """The image itself rides the kickoff, so the first action need not be a view_image at all —
    the defect F1038 records cost a 45-minute run five turns discovering the file."""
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
    """A cheap import guard, nothing more: run-now uploads the picked files through `apiUpload`,
    and a missing import throws before any request is made — which the browser test that owns
    this claim (tests/ui/conversations/test_attachment_picker.py, where the ORDER of the two POSTs is read off
    the wire) would then report as a silent absence rather than a broken page."""
    src = (STATIC / "views" / "routine" / "page.js").read_text(encoding="utf-8")
    imports = src[:src.index("export async function render")]
    assert re.search(r"^import \{[^}]*\bapiUpload\b[^}]*\} from \"/static/data/api\.js\";", imports,
                     re.MULTILINE)
