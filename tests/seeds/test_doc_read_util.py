"""The seeded `doc-read` util (`util-seed/utils/doc-read`) as far as it goes without its
converters: what it refuses, which pages it takes, and which it sends to OCR. The conversions
themselves are its selftest's, which runs with them installed (tests/seeds/test_seeds.py).
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
import zipfile
from types import SimpleNamespace

import pytest

from seed_utils import load_seed_util


@pytest.fixture
def util():
    return load_seed_util("doc-read")


@pytest.fixture
def call(util, monkeypatch, capsys):
    """`gu doc-read …` in-process: (exit code, stdout, stderr)."""
    def _call(*argv: object):
        monkeypatch.setattr(sys, "argv", ["main.py", *map(str, argv)])
        return util.main(), *capsys.readouterr()
    return _call


@pytest.fixture
def docx(tmp_path):
    path = tmp_path / "memo.docx"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("[Content_Types].xml", "<x/>")
        zf.writestr("word/document.xml", "<x/>")
    return path


@pytest.mark.parametrize(("spec", "window"), [
    (None, (1, 20, True)), ("3-7", (3, 7, False)), ("12", (12, 12, False)),
    ("40-", (40, 50, False)), ("-5", (1, 5, False)), ("45-99", (45, 50, False)),
    ("2-40", (2, 21, True))])
def test_a_page_window(util, spec, window):
    assert util.page_window(spec, 50, 20) == window


@pytest.mark.parametrize("spec", ["7-3", "x", "60", "0", "-", "1-2-3"])
def test_a_window_that_names_no_page_is_refused(util, spec):
    with pytest.raises(ValueError, match="page"):
        util.page_window(spec, 50, 20)


def test_what_it_cannot_read_exits_1(call, util, docx, tmp_path, monkeypatch):
    note = tmp_path / "notes.md"
    note.write_text("A note that mentions %PDF-1.7 headers.\n")
    assert call(note)[::2] == (
        1, "error: notes.md is not a PDF or an Office (docx/pptx/xlsx) document\n")
    assert "error: not a file: " in call(tmp_path / "gone.pdf")[2]
    assert "--max-pages must be at least 1" in call(docx, "--max-pages", "0")[2]
    monkeypatch.setattr(util, "OFFICE_MAX_BYTES", 10)
    assert "over the 10-byte cap for an Office document" in call(docx)[2]
    assert call()[0] == 2


def test_the_markdown_goes_to_stdout_or_whole_into_out(call, util, docx, tmp_path, monkeypatch):
    monkeypatch.setattr(util, "convert_office", lambda path, kind: ("# Memo\n", {"format": kind}))
    assert call(docx) == (0, "# Memo\n", "[docx → 7 chars of Markdown]\n")
    summary = {"source": str(docx), "format": "docx", "chars": 7}
    assert json.loads(call(docx, "--json")[1]) == {**summary, "markdown": "# Memo\n"}
    out = tmp_path / "memo.md"
    code, printed, _ = call(docx, "--json", "--out", out)
    assert (code, json.loads(printed)) == (0, {**summary, "out": str(out)})
    assert out.read_text() == "# Memo\n"
    assert not list(tmp_path.glob(".memo.md.*"))


# ---- OCR --------------------------------------------------------------------------------------


@pytest.fixture
def vision(util, monkeypatch):
    """Answer `gu vision` from a list of (exit code, stdout, stderr); the pages it was asked."""
    asked: list[str] = []

    def answer(*answers):
        left = iter(answers)

        def fake(argv, **_kwargs):
            asked.append(argv[2].rpartition("/")[2])
            reply = next(left)
            if isinstance(reply, Exception):
                raise reply
            return subprocess.CompletedProcess(argv, *reply)
        monkeypatch.setattr(util.subprocess, "run", fake)
        return asked
    return answer


def _render(**_settings):
    """A page image that is written nowhere: `gu vision` is faked, so nothing opens it."""
    return SimpleNamespace(save=lambda _path: None)


#: Any page of any document.
PAGES = [SimpleNamespace(get_pixmap=_render)] * 9


def test_one_unreadable_page_does_not_stop_the_next(util, vision):
    vision((1, "", "refused"), (0, '{"text": "words"}', ""))
    assert util.ocr(PAGES, [2, 5], time.monotonic() + 600) == (
        {5: "words"}, {"done": [5], "failed": {"2": "refused"}, "skipped": []})


@pytest.mark.parametrize("reply", [
    (1, "", "error: OPENROUTER_VISION_KEY is not set"), (2, "", "gu: no util named 'vision'"),
    FileNotFoundError("no gu")], ids=["no key", "no util", "no dispatcher"])
def test_a_vision_that_can_read_nothing_is_asked_once(util, vision, reply):
    asked = vision(reply)
    texts, report = util.ocr(PAGES, [2, 5, 7], time.monotonic() + 600)
    assert asked == ["page-2.png"]
    assert (texts, list(report["failed"])) == ({}, ["2", "5", "7"])
    assert len(set(report["failed"].values())) == 1


def test_past_the_deadline_a_page_is_named_and_never_started(util, vision):
    asked = vision()
    assert util.ocr(PAGES, [2], time.monotonic())[1] == {"done": [], "failed": {}, "skipped": [2]}
    assert asked == []
