"""The prompt guide quotes the jail's own note word for word, as the run reads it."""

from pathlib import Path

from rsched.sandbox.jailnotes import CARVED_NOTE


def test_the_prompt_guide_quotes_the_note_as_the_run_reads_it():
    guide = Path(__file__).parents[2] / "docs" / "prompt-anatomy.md"
    assert f"`[note] <root>: {CARVED_NOTE}`" in guide.read_text(encoding="utf-8")
