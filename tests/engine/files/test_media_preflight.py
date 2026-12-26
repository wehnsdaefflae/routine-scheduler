"""Whether a file may ride a message natively, decided before it is sent: one oversized image makes a
provider refuse the whole message, so a file over a bound is described instead and the run is told
its measured size."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

from media_ctx import MediaEndpoint, media_ctx
from rsched.endpoints import media_types
from rsched.engine.files import mediaops
from rsched.engine.observations.files import view_image


def _png(path, width, height):
    """A real, structurally valid PNG of the given dimensions — header fields the reader parses
    plus a CRC'd IHDR, written without Pillow so the test has no dependency the engine lacks."""
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    chunk = b"IHDR" + ihdr
    data = (b"\x89PNG\r\n\x1a\n"
            + struct.pack(">I", len(ihdr)) + chunk + struct.pack(">I", zlib.crc32(chunk))
            + struct.pack(">I", 0) + b"IEND" + struct.pack(">I", zlib.crc32(b"IEND")))
    path.write_bytes(data)
    return path


def _gif(path, width, height):
    path.write_bytes(b"GIF89a" + struct.pack("<HH", width, height) + b"\x00" * 10)
    return path


def _jpeg(path, width, height):
    """SOI, one APP0 to be skipped, then an SOF0 frame header — the marker walk's real shape."""
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00" + b"\x00" * 9
    sof0 = b"\xff\xc0" + struct.pack(">H", 17) + b"\x08" + struct.pack(">HH", height, width) \
        + b"\x03" + b"\x00" * 9
    path.write_bytes(b"\xff\xd8" + app0 + sof0 + b"\xff\xd9")
    return path


def _webp_vp8x(path, width, height):
    body = b"WEBPVP8X" + struct.pack("<I", 10) + b"\x00" * 4 \
        + (width - 1).to_bytes(3, "little") + (height - 1).to_bytes(3, "little")
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
    return path


def test_image_dimensions_reads_every_native_format(tmp_path):
    """A bound that only read PNG would catch a screenshot and miss a photo."""

    assert media_types.image_dimensions(_png(tmp_path / "a.png", 1234, 567)) == (1234, 567)
    assert media_types.image_dimensions(_gif(tmp_path / "b.gif", 640, 480)) == (640, 480)
    assert media_types.image_dimensions(_jpeg(tmp_path / "c.jpg", 4032, 3024)) == (4032, 3024)
    assert media_types.image_dimensions(_webp_vp8x(tmp_path / "d.webp", 800, 600)) == (800, 600)


def test_an_unmeasurable_file_reads_as_unknown_and_never_as_within_the_limit(tmp_path):
    """None means "could not measure"; read as "fine", it would pass a bound the file was never
    checked against."""

    broken = tmp_path / "truncated.png"
    broken.write_bytes(b"\x89PNG\r\n\x1a\n")          # header only, no IHDR
    assert media_types.image_dimensions(broken) is None
    assert media_types.image_dimensions(tmp_path / "absent.png") is None
    nonsense = tmp_path / "x.png"
    nonsense.write_bytes(b"not an image at all")
    assert media_types.image_dimensions(nonsense) is None


def test_the_pixel_limit_is_the_one_the_provider_named():
    """The constant is the number a provider's refusal states, the text test_media_fallback.py
    keeps."""

    assert media_types.NATIVE_MEDIA_MAX_PIXELS_PER_SIDE == 2000


def test_oversize_reason_names_the_limit_and_the_files_own_size(tmp_path):
    """A run told only "too big" cannot act; one told both numbers can downscale and look again."""

    ok = _png(tmp_path / "small.png", 1000, 800)
    assert media_types.oversize_reason(ok, "image/png") is None

    tall = _png(tmp_path / "tall.png", 1200, 9000)
    reason = media_types.oversize_reason(tall, "image/png")
    assert reason and "9000" in reason and "2000" in reason, reason
    assert "1200x9000" in reason, reason
    assert "whole message" in reason.lower() or "WHOLE message" in reason, reason

    wide = _png(tmp_path / "wide.png", 12000, 300)
    assert "12000x300" in (media_types.oversize_reason(wide, "image/png") or ""), "the WIDE side counts too"


def test_oversize_reason_judges_a_pdf_by_bytes_alone(tmp_path, monkeypatch):
    """A PDF has no pixel dimensions to measure, so the pixel bound must not be applied to one —
    a PDF that reads as unmeasurable must not be refused for being unmeasurable."""

    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(b"%PDF-1.7\n" + b"x" * 2048)
    assert media_types.oversize_reason(pdf, "application/pdf") is None
    monkeypatch.setattr(media_types, "NATIVE_MEDIA_MAX_BYTES", 16)
    assert "ceiling" in (media_types.oversize_reason(pdf, "application/pdf") or "")


def test_an_oversized_image_is_described_instead_of_sent_and_the_run_is_told_why(tmp_path):
    """On a model that can see images, a file too large to send goes to the vision util with its
    measured size, and no media entry is made: that entry is what the provider would refuse the
    whole message over."""

    ctx = media_ctx(tmp_path, MediaEndpoint(multimodal=True))
    _png(tmp_path / "huge.png", 6000, media_types.NATIVE_MEDIA_MAX_PIXELS_PER_SIDE + 1)

    obs = mediaops.do_view_image({"kind": "view_image", "path": "huge.png"}, ctx)
    assert "media" not in obs, (
        "the oversized image was still attached — the pre-flight did not prevent the 400")
    f = obs["files"][0]
    assert f.get("via") == "vision-util"
    assert f.get("native") is not True
    assert "2001" in f["oversize"] and "2000" in f["oversize"], f["oversize"]

    # The measurement must reach the model through BOTH renderings, because which one it gets
    # depends on whether the vision util is installed — and in neither case may the run be left
    # with an unactionable "could not" when the actionable fact is a size it can reduce.
    rendered = view_image(obs)
    assert "2001" in rendered, (
        "the file's measured size never reached the model, so the run cannot know to downscale "
        f"it: {rendered}")
    assert "can't view it directly" not in rendered, (
        "a multimodal run told its model cannot view images is told something false — the file "
        f"was too big, which is actionable: {rendered}")

    # (a) the description SUCCEEDED → the line says it was too large to show directly
    shown = {**obs, "files": [{**f, "error": None, "text": "DESCRIBED",
                                   "via": "vision-util"}]}
    shown["files"][0].pop("error")
    text_ok = view_image(shown)
    assert "TOO LARGE to show you directly" in text_ok, text_ok
    assert "2001" in text_ok and "2000" in text_ok, text_ok

    # (b) the description FAILED too → the failure still reads as a failure and the
    # measurement rides along
    failed = {**obs, "files": [{"path": "huge.png", "via": "vision-util",
                                "error": "the `vision` util is not installed",
                                "oversize": f["oversize"]}]}
    text_bad = view_image(failed)
    assert "NOT SHOWN" in text_bad and "describe nothing from it" in text_bad, text_bad
    assert "2001" in text_bad, (
        "a file too large to send AND impossible to describe left the run with no measurement "
        f"at all: {text_bad}")


def test_a_within_limit_image_still_rides_the_message_natively(tmp_path):
    """The pre-flight must not cost the ordinary case. A normal screenshot is still attached."""
    ctx = media_ctx(tmp_path, MediaEndpoint(multimodal=True))
    _png(tmp_path / "fine.png", 1600, 900)
    obs = mediaops.do_view_image({"kind": "view_image", "path": "fine.png"}, ctx)
    assert obs["files"][0].get("native") is True
    assert obs["media"] and obs["media"][0]["media_type"] == "image/png"
    assert "oversize" not in obs["files"][0]


def test_auto_attach_uses_the_same_pre_flight_as_view_image(tmp_path):
    """One predicate serves both, so a message's own screenshot cannot carry an image view_image
    would have held back."""
    ctx = media_ctx(tmp_path, MediaEndpoint(multimodal=True))
    _png(tmp_path / "ok.png", 1024, 768)
    _png(tmp_path / "giant.png", 9000, 9000)
    got = mediaops.media_from_paths(ctx, ["ok.png", "giant.png"])
    assert [Path(m["path"]).name for m in got] == ["ok.png"], got


# ---- the auto-attach of a message's own files -------------------------------------------------


def test_media_from_paths_filters(tmp_path):
    (tmp_path / "a.png").write_bytes(b"x")
    (tmp_path / "b.txt").write_text("x")
    (tmp_path / "c.pdf").write_bytes(b"x")
    out = mediaops.media_from_paths(media_ctx(tmp_path, MediaEndpoint(True)),
                                    ["a.png", "b.txt", "c.pdf", "missing.png"])
    assert {m["media_type"] for m in out} == {"image/png", "application/pdf"}
    assert mediaops.media_from_paths(media_ctx(tmp_path, MediaEndpoint(False)), ["a.png"]) == []


def test_the_auto_attach_scanner_survives_a_file_it_cannot_show(tmp_path):
    """The shared predicate answers None for such a file, and one of them must not cost the other
    attachments of the same message."""
    (tmp_path / "ok.png").write_bytes(b"IMG")
    (tmp_path / "huge.png").write_bytes(b"\0" * (9 * 1024 * 1024))
    (tmp_path / "notes.txt").write_text("not an image", encoding="utf-8")
    out = mediaops.media_from_paths(media_ctx(tmp_path, MediaEndpoint(True)),
                                    ["huge.png", "ok.png", "notes.txt", "absent.png"])
    assert out == [{"path": str(tmp_path / "ok.png"), "media_type": "image/png"}]


def test_the_predicate_answers_with_the_resolved_path_and_type(tmp_path):
    (tmp_path / "shot.png").write_bytes(b"IMG")
    seen = mediaops.natively_viewable(media_ctx(tmp_path, MediaEndpoint(True)), "shot.png")
    assert seen == (str(tmp_path / "shot.png"), "image/png")
    assert mediaops.natively_viewable(media_ctx(tmp_path, None), "shot.png") is None
