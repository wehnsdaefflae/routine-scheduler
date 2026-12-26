"""The hook stream file: appended to and read back in order, parsed once per process and extended
by what was appended since, and read whole again whenever it stopped being a pure append."""

from __future__ import annotations

import json
import os
from pathlib import Path

from rsched.hooks import store
from rsched.hooks.model import Hook


def _home(tmp_path: Path) -> Path:
    (tmp_path / ".control").mkdir(parents=True, exist_ok=True)
    return tmp_path


def _ids(home: Path) -> list[str]:
    return [h.id for h in store.read_hooks(home)]


def _row(hook_id: str, pad: str = "") -> str:
    return json.dumps(Hook(id=hook_id, source="report", payload={"pad": pad}).as_record()) + "\n"


def test_appends_extend_the_one_parse_and_an_unchanged_stream_is_not_read_again(tmp_path):
    """Each read equals a fresh whole parse, and a stream that did not move hands back the very
    same tuple rather than a second parse of it."""
    home = _home(tmp_path)
    for n in range(3):
        store.append(home, Hook(id=f"h{n}", source="report"))
        assert _ids(home) == [f"h{i}" for i in range(n + 1)]
    assert store.read_hooks(home) is store.read_hooks(home)


def test_a_line_still_being_written_waits_for_its_newline(tmp_path):
    """A half-written row is neither parsed as garbage nor skipped for good: it appears whole on
    the first read after its newline lands."""
    home = _home(tmp_path)
    path = store.hooks_path(home)
    path.write_text(_row("a"))
    assert _ids(home) == ["a"]
    whole = _row("b")
    with path.open("a") as fh:
        fh.write(whole[:10])
    assert _ids(home) == ["a"]
    with path.open("a") as fh:
        fh.write(whole[10:])
    assert _ids(home) == ["a", "b"]


def test_a_replaced_or_trimmed_stream_is_read_whole_again(tmp_path):
    """A restore swaps the file (a new inode) and a hand trim shrinks it; neither may be read as
    an append to the rows already parsed."""
    home = _home(tmp_path)
    path = store.hooks_path(home)
    path.write_text(_row("a") + _row("b"))
    assert _ids(home) == ["a", "b"]
    replacement = path.with_suffix(".new")
    replacement.write_text(_row("x"))
    replacement.replace(path)
    assert _ids(home) == ["x"]
    path.write_text(_row("y", pad="0123456789") + _row("z"))
    assert _ids(home) == ["y", "z"]
    path.write_text(_row("q"))
    assert _ids(home) == ["q"]


def test_a_rewrite_in_place_is_read_whole_whatever_its_length(tmp_path):
    """The same inode rewritten — to the same size, or longer with the old bytes changed — is
    not an append, so the parse starts over rather than trusting the rows it had."""
    home = _home(tmp_path)
    path = store.hooks_path(home)
    path.write_text(_row("a1"))
    assert _ids(home) == ["a1"]
    before = path.stat().st_mtime_ns
    path.write_text(_row("b1"))
    os.utime(path, ns=(before + 10_000_000, before + 10_000_000))
    assert _ids(home) == ["b1"]
    path.write_text(_row("c1", pad="x" * 200) + _row("d1"))
    assert _ids(home) == ["c1", "d1"]


def test_the_first_append_creates_the_stream_and_a_missing_one_reads_as_empty(tmp_path):
    """Nothing has to prepare the file, and a row whose writer gave no time is stamped."""
    assert store.read_hooks(tmp_path) == ()
    store.append(tmp_path, Hook(id="h1"))
    assert store.hooks_path(tmp_path) == tmp_path / ".control" / "hooks.jsonl"
    [row] = store.read_hooks(tmp_path)
    assert row.id == "h1" and row.ts
