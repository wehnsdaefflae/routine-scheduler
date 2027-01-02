"""The digest's tails of notes, ledger and memory index are bounded in CHARACTERS. They keep the
newest lines whole, and say what was clipped and which file holds the rest: a run that is not told
would read the file to find out."""

from __future__ import annotations

from rsched.engine.memory import index, notes
from rsched.engine.prompt import digesttail
from rsched.runs import ledger


def test_a_block_that_fits_is_untouched():
    """Most tails are small."""
    text = "a line\nanother line\n" * 5
    assert digesttail.clip(text) == text
    assert "clipped" not in digesttail.clip(text)


def test_a_clipped_block_says_so_and_names_where_the_whole_is():
    """The marker itself does not blow the budget."""
    body = "\n".join(f"line {i} " + "x" * 80 for i in range(200))
    out = digesttail.clip(body, read_with="state/notes.md")
    assert len(out) <= digesttail.TAIL_BUDGET + 200
    assert "more characters clipped" in out
    assert "state/notes.md holds it whole" in out


def test_a_clip_lands_on_a_line_boundary():
    """Half a sentence reads as if the engine had lost the rest."""
    body = "\n".join("x" * 60 for _ in range(200))
    out = digesttail.clip(body)
    kept = out.split("\n[...")[0]
    assert all(line == "x" * 60 for line in kept.splitlines() if line)


def test_a_budget_below_the_floor_is_not_a_clip():
    """There the marker would cost more than the clip saves."""
    body = "y" * 500
    assert digesttail.clip(body, budget=10) == body


def test_the_notes_tail_keeps_the_newest_notes(tmp_path):
    """A run needs what just happened; the older half is one read away."""
    d = tmp_path / "r"
    (d / "state").mkdir(parents=True)
    lines = [f"- [stamp {i}] " + "n" * 400 for i in range(40)]
    (d / "state" / "notes.md").write_text("\n".join(lines), encoding="utf-8")
    out = notes.tail(d)
    assert len(out) <= digesttail.TAIL_BUDGET + 200
    assert "[stamp 39]" in out
    assert "[stamp 0]" not in out
    assert "clipped" in out and "state/notes.md" in out


def test_the_notes_tail_is_untouched_when_it_fits(tmp_path):
    d = tmp_path / "r"
    (d / "state").mkdir(parents=True)
    (d / "state" / "notes.md").write_text("- one\n- two\n- three\n", encoding="utf-8")
    assert notes.tail(d) == "- one\n- two\n- three"


def test_the_ledger_tail_keeps_the_newest_entries(tmp_path):
    """Under the heading that says whose record it is."""
    d = tmp_path / "r"
    d.mkdir()
    entries = "".join(
        f"### 2026110{i % 10}-120000 · ok · 10 turns\n\n" + ("summary " * 60) + "\n\n"
        for i in range(12))
    (d / ledger.FILE).write_text("# Ledger\n\n" + entries, encoding="utf-8")
    out = digesttail.ledger_tail(d)
    assert len(out) <= digesttail.TAIL_BUDGET + 400
    assert out.startswith("LEDGER — the engine's record")
    assert "more characters of older entries clipped" in out
    assert ledger.FILE in out


def test_the_memory_index_block_is_bounded(tmp_path):
    """In a mature store it is the largest block of the digest."""
    text = "\n".join(f"- note-{i}.md: " + ("what this note holds, " * 12) for i in range(60))
    blocks = index.digest_blocks(text)
    assert blocks
    assert len(blocks[0]) <= digesttail.TAIL_BUDGET + 300
    assert ".memory/INDEX.md" in blocks[0]


def test_a_small_memory_index_is_shown_whole(tmp_path):
    text = "- one.md: the first\n- two.md: the second\n"
    blocks = index.digest_blocks(text)
    assert "one.md" in blocks[0] and "two.md" in blocks[0]
    assert "clipped" not in blocks[0]


def test_the_newest_last_clip_says_what_went_and_where_the_whole_is():
    """`clip_newest` is `clip`'s sibling for a tail whose END orients: it drops from the FRONT,
    so its marker names what the reader would go back for, in that reader's own terms."""
    lines = [f"- line {i} " + "z" * 200 for i in range(40)]
    out = digesttail.clip_newest(lines, read_with="state/notes.md", what="older notes")
    assert out.splitlines()[-2].startswith("- line 39")       # the newest is kept, and kept last
    assert "- line 0 " not in out
    assert "more characters of older notes clipped — state/notes.md holds them whole" in out
    assert digesttail.clip_newest(["- one", "- two"], read_with="x") == "- one\n- two"


def test_both_history_tails_carry_the_owner_modules_marker(tmp_path, monkeypatch):
    """The idiom's hardest-won property is the WORDING (F660), so one home writes it: neuter the
    owner and BOTH tails must go quiet, which a hand-rolled copy in either would survive."""
    d = tmp_path / "r"
    (d / "state").mkdir(parents=True)
    (d / "state" / "notes.md").write_text(
        "\n".join(f"- [stamp {i}] " + "n" * 400 for i in range(40)), encoding="utf-8")
    (d / ledger.FILE).write_text(
        "# Ledger\n\n" + "".join(f"### 2026110{i % 10}-120000 · ok · 10 turns\n\n"
                                 + ("summary " * 60) + "\n\n" for i in range(12)),
        encoding="utf-8")
    monkeypatch.setattr(digesttail, "clip_newest",
                        lambda lines, **kw: "\n".join(lines))
    assert "clipped" not in notes.tail(d)
    assert "clipped" not in digesttail.ledger_tail(d)


def test_the_newest_lines_are_kept_in_order_and_one_always_is():
    """Newest last, and a single line over the budget is shown whole rather than dropped."""
    lines = ["old " * 5, "mid " * 5, "new " * 5]
    kept, size = digesttail.newest_within(lines, 45)
    assert kept == lines[1:]
    assert size == sum(len(line) + 1 for line in kept)
    assert digesttail.newest_within(lines, 1) == ([lines[-1]], len(lines[-1]) + 1)
    assert digesttail.newest_within([], 100) == ([], 0)
