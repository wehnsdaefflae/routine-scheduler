"""`edit_file` refuses what it could only damage, a binary, an oversized or a non-UTF-8 file, and an
anchor that is not there is answered with the closest line the file does hold."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from rsched.engine.files import read, write


def _ctx(tmp_path):
    return SimpleNamespace(routine=SimpleNamespace(dir=tmp_path, fs_read_roots=[]),
                           grants=None, depth=0, seen_paths=set(), read_roots=list,
                           write_roots=list,
                           server=SimpleNamespace(routines_home=tmp_path / "routines"))


def _never_read(*_a, **_kw):
    pytest.fail("the file's text was read — the refusal must come from the stat and the sniff")


def _edit(ctx, path):
    return write.do_edit_file({"kind": "edit_file", "path": path, "anchor": "abc",
                                 "replacement": "xyz"}, ctx)


def test_edit_file_refuses_a_binary_or_oversized_file_before_any_decode(tmp_path, monkeypatch):
    blob = tmp_path / "shot.png"
    blob.write_bytes(b"\x89PNG\r\n\x1a\n\x00abc")
    big = tmp_path / "big.log"
    big.write_text("abc" + "x" * 2_497, encoding="utf-8")
    monkeypatch.setattr(read, "READ_MAX_BYTES", 1_000)
    monkeypatch.setattr(Path, "read_text", _never_read)
    binary = _edit(_ctx(tmp_path), "shot.png")
    oversized = _edit(_ctx(tmp_path), "big.log")
    monkeypatch.undo()
    assert binary["error"].startswith("a binary file — edit_file rewrites UTF-8 text")
    assert oversized["error"].startswith("2,500 bytes, over the 1,000 cap")
    assert blob.read_bytes() == b"\x89PNG\r\n\x1a\n\x00abc"
    assert big.read_text(encoding="utf-8").startswith("abc")


def test_edit_file_refuses_text_that_is_not_utf8_and_keeps_its_bytes(tmp_path):
    """Latin-1 passes the binary sniff, and a lossy decode written back would replace every
    accented letter, so the edit is refused and the bytes stay."""
    menu = tmp_path / "menu.txt"
    menu.write_bytes("café abc\n".encode("latin-1"))
    obs = _edit(_ctx(tmp_path), "menu.txt")
    assert obs["error"].startswith("not UTF-8 text (invalid continuation byte at byte 3)")
    assert menu.read_bytes() == "café abc\n".encode("latin-1")


def test_edit_file_near_miss_hint_shows_true_line(tmp_path):
    """An anchor that differs from the file by one lookalike character (here a hyphen for an em
    dash) is answered with the closest line's true bytes, so the caller copies them instead of
    guessing across turns."""
    (tmp_path / "note.md").write_text("take B — see run.py\nnext line\n", encoding="utf-8")
    obs = write.do_edit_file(
        {"kind": "edit_file", "path": "note.md",
         "anchor": "take B - see run.py", "replacement": "x"},   # hyphen, not em-dash
        _ctx(tmp_path))
    assert "anchor not found" in obs["error"]
    assert "Closest line" in obs["error"]
    assert "\\u2014" in obs["error"] or "—" in obs["error"]   # repr() reveals the em-dash
    # a genuinely absent anchor gets no misleading hint
    obs2 = write.do_edit_file(
        {"kind": "edit_file", "path": "note.md",
         "anchor": "completely unrelated content xyzzy", "replacement": "x"},
        _ctx(tmp_path))
    assert "Closest line" not in obs2["error"]
