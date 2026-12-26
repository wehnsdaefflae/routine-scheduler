"""`read_file` holds only the requested window in memory: a binary or oversized file is refused from
its size and an 8 KiB sniff before anything is decoded, and a directory reads as its listing."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from rsched.engine.files import read, readwindow, write
from rsched.engine.loop.history import seen_paths
from rsched.engine.observations.files import read_file


def _ctx(tmp_path):
    return SimpleNamespace(routine=SimpleNamespace(dir=tmp_path, fs_read_roots=[]),
                           grants=None, depth=0, seen_paths=set(), read_roots=list,
                           write_roots=list,
                           server=SimpleNamespace(routines_home=tmp_path / "routines"))


def _never_read(*_a, **_kw):
    pytest.fail("the file's text was read — the refusal must come from the stat and the sniff")


# ---- the normal file: shape and window unchanged ---------------------------------------------


def test_windowed_read_of_a_normal_file_is_unchanged(tmp_path):
    f = tmp_path / "notes.txt"
    f.write_text("".join(f"row {i}\n" for i in range(1, 51)), encoding="utf-8")
    ctx = _ctx(tmp_path)
    obs = read._read_one("notes.txt", {"start_line": 11, "max_lines": 5}, ctx)
    assert obs == {"path": "notes.txt", "start_line": 11, "end_line": 15, "total_lines": 50,
                   "content": "row 11\nrow 12\nrow 13\nrow 14\nrow 15", "truncated": False}
    assert str(f) in ctx.seen_paths
    # defaults: from line 1, 200 lines — and total_lines is the real count
    whole = read._read_one("notes.txt", {}, ctx)
    assert whole["start_line"] == 1 and whole["end_line"] == 50 and whole["total_lines"] == 50
    assert whole["content"].splitlines()[-1] == "row 50"
    # a window past the end is empty, with the count still real (end_line clamps to it)
    past = read._read_one("notes.txt", {"start_line": 100}, ctx)
    assert past["content"] == "" and past["total_lines"] == 50 and past["end_line"] == 50
    # CRLF, a missing final newline, an empty file: numbered as splitlines() numbered them
    (tmp_path / "crlf.txt").write_bytes(b"a\r\nb\r\nc")
    assert read._read_one("crlf.txt", {}, ctx)["content"] == "a\nb\nc"
    (tmp_path / "empty.txt").write_bytes(b"")
    empty = read._read_one("empty.txt", {}, ctx)
    assert empty["content"] == "" and empty["total_lines"] == 0 and empty["end_line"] == 0
    # a larger ask is served at the 500-line bar — and the observation SAYS so
    (tmp_path / "long.txt").write_text("x\n" * 700, encoding="utf-8")
    capped = read._read_one("long.txt", {"max_lines": 5000}, ctx)
    assert capped["end_line"] == 500 and capped["max_lines_capped"] == 5000
    assert "max_lines 5000 was served as 500" in read_file(
        {"kind": "read_file", **capped})


def test_a_negative_start_line_reads_the_tail(tmp_path):
    """`start_line: -N` is the last N lines, how a run asks for a log's newest rows without knowing
    its length."""
    (tmp_path / "days.jsonl").write_text("".join(f"row {i}\n" for i in range(1, 51)),
                                         encoding="utf-8")
    ctx = _ctx(tmp_path)
    tail = read._read_one("days.jsonl", {"start_line": -3}, ctx)
    assert (tail["start_line"], tail["end_line"], tail["total_lines"]) == (48, 50, 50)
    assert tail["content"] == "row 48\nrow 49\nrow 50"
    assert "lines 48-50 of 50" in read_file({"kind": "read_file", **tail})
    # a tail longer than the file is the whole file; max_lines still bounds the window
    assert read._read_one("days.jsonl", {"start_line": -80}, ctx)["start_line"] == 1
    head = read._read_one("days.jsonl", {"start_line": -40, "max_lines": 2}, ctx)
    assert head["content"] == "row 11\nrow 12" and head["end_line"] == 12


def test_a_missing_file_is_still_an_ordinary_error(tmp_path):
    obs = read._read_one("nope.txt", {}, _ctx(tmp_path))
    assert "No such file" in obs["error"] and "size" not in obs


# ---- the two refusals: decided before any decode ---------------------------------------------


def test_oversized_file_is_refused_from_its_stat(tmp_path, monkeypatch):
    monkeypatch.setattr(read, "READ_MAX_BYTES", 1_000)
    monkeypatch.setattr(readwindow, "window", _never_read)
    big = tmp_path / "big.log"
    big.write_text("x" * 2_500, encoding="utf-8")
    ctx = _ctx(tmp_path)
    obs = read._read_one("big.log", {}, ctx)
    assert obs["size"] == 2_500                       # the actual size, to reason about
    assert "2,500 bytes exceeds the read_file cap of 1,000 bytes" in obs["error"]
    assert "shell (head / sed -n)" in obs["error"]
    assert "content" not in obs
    assert str(big) in ctx.seen_paths                 # a stat IS a look: the delete gate holds
    # a file exactly at the cap is read
    (tmp_path / "edge.log").write_text("y" * 1_000, encoding="utf-8")
    monkeypatch.setattr(readwindow, "window", lambda lines, s, m: (list(lines), 1, s))
    assert read._read_one("edge.log", {}, ctx)["total_lines"] == 1


def test_the_cap_stays_far_below_what_hurts_a_small_host():
    # the host that thrashed has 3.4 GB; errors="replace" decoding doubles a binary's size
    assert read.READ_MAX_BYTES <= 16 * 1024 * 1024


def test_binary_file_is_refused_before_any_decode(tmp_path, monkeypatch):
    monkeypatch.setattr(readwindow, "window", _never_read)
    blob = tmp_path / "clip.mkv"
    blob.write_bytes(b"\x1aE\xdf\xa3" + b"\x00" * 100 + bytes(range(256)) * 10)
    ctx = _ctx(tmp_path)
    obs = read._read_one("clip.mkv", {"max_lines": 1}, ctx)
    assert obs["error"].startswith(f"binary file ({blob.stat().st_size:,} bytes)")
    assert obs["size"] == blob.stat().st_size and "content" not in obs
    assert str(blob) in ctx.seen_paths
    # a NUL past the sniff window is not seen — the cap, not the sniff, bounds that case
    late = tmp_path / "late.bin"
    late.write_bytes(b"t" * (read.BINARY_SNIFF_BYTES + 10) + b"\x00")
    monkeypatch.setattr(readwindow, "window", lambda lines, s, m: (list(lines), 1, s))
    assert "content" in read._read_one("late.bin", {}, ctx)
    # utf-8 text with no NUL is text whatever its extension — and a batched read mixes both
    (tmp_path / "notes.bin").write_text("plain text\n", encoding="utf-8")
    batch = read.do_read_file({"paths": ["notes.bin", "clip.mkv"]}, ctx)["files"]
    assert "content" in batch[0] and batch[1]["error"].startswith("binary file")
    rendered = read_file({"kind": "read_file", "files": batch})
    assert "--- clip.mkv FAILED: binary file" in rendered


# ---- a directory reads as its listing --------------------------------------------------------


def test_directory_reads_as_its_listing(tmp_path):
    pack = tmp_path / "Show S01"
    pack.mkdir()
    (pack / "e02.mkv").write_bytes(b"\x00" * 300)
    (pack / "e01.mkv").write_bytes(b"\x00" * 200)
    (pack / "extras").mkdir()
    (pack / "link").symlink_to(pack / "e01.mkv")
    ctx = _ctx(tmp_path)
    obs = read._read_one("Show S01", {}, ctx)
    assert obs["directory"] is True and obs["total_lines"] == 4 and obs["truncated"] is False
    assert obs["content"].splitlines() == [
        f"file {200:>12}  e01.mkv", f"file {300:>12}  e02.mkv", f"dir  {'-':>12}  extras/",
        f"link {'-':>12}  link -> {pack / 'e01.mkv'}"]
    assert str(pack) in ctx.seen_paths           # the tree is grounded for delete/move
    # a listing pages like a file
    page = read._read_one("Show S01", {"start_line": 3, "max_lines": 1}, ctx)
    assert page["content"] == f"dir  {'-':>12}  extras/" and page["end_line"] == 3
    # the observation names it a listing, single and batched — a file keeps "lines"
    assert read_file({"kind": "read_file", **obs}).startswith(
        "OBSERVATION (read_file Show S01, directory listing, entries 1-4 of 4):")
    assert "(directory listing, entries 1-4 of 4) ---" in read_file(
        {"kind": "read_file", "files": [obs]})
    (tmp_path / "t.txt").write_text("one\n", encoding="utf-8")
    file_obs = read._read_one("t.txt", {}, ctx)
    assert "directory" not in file_obs
    assert "(read_file t.txt, lines 1-1 of 1):" in read_file(
        {"kind": "read_file", **file_obs})


def test_an_empty_directory_lists_nothing(tmp_path):
    (tmp_path / "empty").mkdir()
    obs = read._read_one("empty", {}, _ctx(tmp_path))
    assert obs["directory"] is True and obs["content"] == "" and obs["total_lines"] == 0


def test_write_file_reads_the_replaced_text_only_for_a_checked_format(tmp_path, monkeypatch):
    (tmp_path / "big.log").write_text("old\n" * 1_000, encoding="utf-8")
    monkeypatch.setattr(Path, "read_text", _never_read)
    obs = write.do_write_file({"kind": "write_file", "path": "big.log", "content": "new\n"},
                                _ctx(tmp_path))
    monkeypatch.undo()
    assert "error" not in obs
    assert (tmp_path / "big.log").read_text(encoding="utf-8") == "new\n"


# ---- the resume rebuild counts what the live run counted --------------------------------------


def test_resume_rebuild_counts_listings_and_size_refusals():
    """history.seen_paths must ground on resume exactly what the read grounded live: a
    listing (an ordinary successful read) and a refusal that carries `size`; a refusal
    without one (a missing file, a root refusal) stays unseen."""
    events = [
        {"type": "observation", "payload": {
            "kind": "read_file", "path": "a.txt", "start_line": 1, "end_line": 1,
            "total_lines": 1, "content": "x", "truncated": False}},
        {"type": "observation", "payload": {
            "kind": "read_file", "path": "/srv/videos/pack", "directory": True,
            "start_line": 1, "end_line": 2, "total_lines": 2, "content": "…",
            "truncated": False}},
        {"type": "observation", "payload": {"kind": "read_file", "files": [
            {"path": "/srv/videos/e1.mkv", "size": 1_500_000_000, "error": "binary file …"},
            {"path": "/srv/videos/missing.mkv", "error": "[Errno 2] No such file"}]}},
    ]
    assert seen_paths(events) == ["a.txt", "/srv/videos/pack", "/srv/videos/e1.mkv"]


# ---- a line longer than one observation pages by character -----------------------------------


def test_a_line_longer_than_the_cap_is_read_to_its_end(tmp_path):
    """A single line past the observation cap, a minified JSON for one, pages by character: the
    marker names the `start_char` that continues it, and following it yields the line whole and in
    order."""
    from rsched.engine.observations.truncation import OBS_CAP_CHARS

    line = "".join(f"{i:06d}," for i in range(4_300))          # ~30k chars, one line
    (tmp_path / "spill.out").write_text(f"head\n{line}\ntail\n", encoding="utf-8")
    ctx = _ctx(tmp_path)
    obs = read._read_one("spill.out", {"start_line": 2}, ctx)
    got = obs["content"].split("\n[... ")[0]
    pages = 1
    while obs["truncated"]:
        assert f"start_line=2 start_char={len(got)}" in obs["content"]
        obs = read._read_one("spill.out", {"start_line": 2, "start_char": len(got)}, ctx)
        got += obs["content"].split("\n[... ")[0].split("\n")[0]
        pages += 1
    assert got == line
    assert pages == -(-len(line) // OBS_CAP_CHARS)
    assert obs["start_char"] == (pages - 1) * OBS_CAP_CHARS
    assert "tail" in obs["content"], "the last page runs on into the following lines"


def test_a_part_way_read_says_where_it_entered(tmp_path):
    (tmp_path / "a.txt").write_text("abcdefghij\nsecond\n", encoding="utf-8")
    obs = read._read_one("a.txt", {"start_char": 4}, _ctx(tmp_path))
    assert obs["content"] == "efghij\nsecond"
    assert "lines 1-2 of 2, line 1 from char 4" in read_file(obs)


def test_the_spill_marker_names_the_read_file_arguments_that_reach_the_rest():
    """The marker names the line and the character within it, counted the way read_file splits
    lines, where a lone carriage return (a progress bar) ends a line too."""
    from rsched.engine.observations.truncation import OBS_CAP_CHARS, resume_at, truncate

    text = "progress 10%\rprogress 100%\n" + "y" * (2 * OBS_CAP_CHARS)
    out, _ = truncate(text, keep="head")
    assert f"start_line=3 start_char={OBS_CAP_CHARS - 27}" in out
    assert resume_at("abc\ndef", 4) == "start_line=2"
    assert resume_at("abc\r\ndef", 6) == "start_line=2 start_char=1"


def test_read_file_end_truncates_and_resumes_in_sequence(tmp_path):
    """A file past the observation cap keeps whole lines from the head and names the next
    `start_line`, so a follow-up read continues in order; an elided middle could not be resumed."""
    from types import SimpleNamespace

    from rsched.engine.observations.truncation import OBS_CAP_CHARS

    big = tmp_path / "big.txt"
    big.write_text("\n".join(f"line-{i:05d}-{'x' * 24}" for i in range(4000)))
    ctx = SimpleNamespace(routine=SimpleNamespace(dir=tmp_path, fs_read_roots=[]),
                          grants=None, depth=0, seen_paths=set(), read_roots=list)

    obs = read._read_one("big.txt", {"max_lines": 500}, ctx)
    assert obs["truncated"] is True
    assert "line-00000-" in obs["content"]                  # head preserved
    assert "line-00499-" not in obs["content"]              # tail dropped, not head+tail
    assert obs["end_line"] < 500                            # fewer lines than the window
    assert len(obs["content"]) <= OBS_CAP_CHARS + 300       # bounded (content + marker)
    assert f"start_line={obs['end_line'] + 1}" in obs["content"]

    nxt = read._read_one("big.txt", {"start_line": obs["end_line"] + 1, "max_lines": 500}, ctx)
    assert nxt["start_line"] == obs["end_line"] + 1         # resumes in sequence
    assert f"line-{obs['end_line']:05d}-" in nxt["content"]  # the next line is now shown
