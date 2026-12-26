"""Archiving a conversation's middle: the model describes content, the ENGINE names the files and
writes the index over them, and a pass lands whole or not at all. A reply that cannot be used
leaves nothing behind, so the deterministic digest stands."""

from __future__ import annotations

import os

import pytest

from rsched.config import ModelRef
from rsched.endpoints.base import Completion
from rsched.engine.loop.historyarchive import archive_middle

REF = ModelRef("e", "m")
MIDDLE = [{"role": "assistant", "content": f"m{i}"} for i in range(20)]


class _Archivist:
    """Answers every archival call with `files`, and keeps the prompt and the timeout it got."""

    def __init__(self, *files: tuple[str, str, str], text: str = ""):
        self.reply = Completion(text=text, usage={"in": 1, "out": 1}, parsed=None if text else {
            "files": [{"name": n, "about": a, "content": c} for n, a, c in files]})
        self.prompt, self.timeouts = "", []

    def complete(self, messages, *, timeout, **_kw):
        self.prompt = messages[-1]["content"]
        self.timeouts.append(timeout)
        return self.reply


@pytest.fixture
def run_dir(tmp_path):
    path = tmp_path / "runs" / "20260710-070000"
    path.mkdir(parents=True)
    return path


def _indexed(run_dir) -> dict[str, str]:
    """The index as the run reads it: filename -> description."""
    lines = (run_dir / "history" / "INDEX.md").read_text(encoding="utf-8").splitlines()
    return dict(line[3:].split("` — ") for line in lines if line.startswith("- `"))


def _files(run_dir) -> set[str]:
    """The archived files. The run dir holds `history` alone: no build or displaced directory is
    ever left beside it."""
    assert [p.name for p in run_dir.iterdir()] == ["history"]
    return {p.name for p in (run_dir / "history").glob("*.md")} - {"INDEX.md"}


def test_the_index_names_the_files_as_they_were_written(run_dir):
    """The engine renames what the model hands back, so the engine writes the index: one the
    model authored would name files that do not exist."""
    info = archive_middle(MIDDLE, _Archivist(("Research Notes!", "what we found", "X\nY"),
                                             ("decisions", "choices made", "chose Z")),
                          REF, run_dir, 12)
    assert _indexed(run_dir) == {"t12-research-notes.md": "what we found",
                                 "t12-decisions.md": "choices made"}
    assert _files(run_dir) == set(_indexed(run_dir))
    assert (run_dir / "history" / "t12-research-notes.md").read_text().strip() == "X\nY"
    assert (info["mode"], info["history_files"], info["elided_messages"]) == \
        ("llm-history", 2, len(MIDDLE))


def test_a_pass_reports_what_it_spent_and_on_which_model(run_dir):
    """The archival's spend is folded into the run's usage on the turn it lands."""
    info = archive_middle(MIDDLE, _Archivist(("n", "a", "c")), REF, run_dir, 0)
    assert info["usage"] == {"in": 1, "out": 1} and info["model"] == "e/m"


def test_a_later_pass_adds_to_the_archive_without_showing_the_model_the_index(run_dir):
    """Carrying the earlier entries forward is the engine's job: a model asked to do it drops
    some."""
    archive_middle(MIDDLE, _Archivist(("alpha", "first findings", "1")), REF, run_dir, 10)
    later = _Archivist(("beta", "later findings", "2"))
    archive_middle(MIDDLE, later, REF, run_dir, 20)
    assert _indexed(run_dir) == {"t10-alpha.md": "first findings",
                                 "t20-beta.md": "later findings"}
    assert _files(run_dir) == set(_indexed(run_dir))
    assert "t10-alpha" not in later.prompt and "first findings" not in later.prompt


def test_every_archived_file_has_an_index_line_even_an_undescribed_one(run_dir):
    """A file whose line was lost, or whose description came back blank, is still on the map."""
    (run_dir / "history").mkdir()
    (run_dir / "history" / "t1-orphan.md").write_text("older\n", encoding="utf-8")
    (run_dir / "history" / "INDEX.md").write_text("# stale\n", encoding="utf-8")
    archive_middle(MIDDLE, _Archivist(("new-topic", "", "c")), REF, run_dir, 7)
    assert _indexed(run_dir) == {"t1-orphan.md": "(archived in an earlier pass)",
                                 "t7-new-topic.md": "(no description)"}
    assert _files(run_dir) == set(_indexed(run_dir))


def test_the_model_is_asked_to_describe_and_never_to_name_a_file(run_dir):
    """Naming is what makes an index a map to files that do not exist."""
    archivist = _Archivist(("n", "a", "c"))
    archive_middle(MIDDLE, archivist, REF, run_dir, 0)
    assert "never refer to a file by name" in archivist.prompt
    assert "{files: [{name, about, content}]}" in archivist.prompt


@pytest.mark.parametrize(("chars", "timeout"), [
    (1_000, 180), (450_000, 300), (1_300_000, 540), (2_000_000, 600)])
def test_the_timeout_grows_with_the_middle_being_read(run_dir, chars, timeout):
    """A fixed bound fails every pass over a large middle; the endpoint default caps it (F376)."""
    archivist = _Archivist(("n", "a", "c"))
    archive_middle([{"role": "assistant", "content": "x" * chars}], archivist, REF, run_dir, 0)
    assert archivist.timeouts == [timeout]


def test_a_swap_that_fails_leaves_the_prior_history_as_it_was(run_dir, monkeypatch):
    """The failure propagates, so the caller falls back to the digest, and the half-built archive
    is removed."""
    archive_middle(MIDDLE, _Archivist(("kept", "prior notes", "prior")), REF, run_dir, 5)

    def boom(_src, _dst):
        raise OSError("disk went away")

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", boom)
        with pytest.raises(OSError, match="disk went away"):
            archive_middle(MIDDLE, _Archivist(("gamma", "new", "new")), REF, run_dir, 30)
    assert _indexed(run_dir) == {"t5-kept.md": "prior notes"}
    assert _files(run_dir) == {"t5-kept.md"}
    assert (run_dir / "history" / "t5-kept.md").read_text() == "prior\n"


def test_a_reply_without_files_archives_nothing(run_dir):
    """None tells the caller that the archive degraded."""
    assert archive_middle(MIDDLE, _Archivist(), REF, run_dir, 0) is None
    assert list(run_dir.iterdir()) == []


def test_a_reply_in_prose_names_the_model_and_what_it_said(run_dir):
    """A weak archival model is diagnosed from this error, which a bare JSON one would hide
    (F309)."""
    with pytest.raises(RuntimeError, match=r"e/m.*non-JSON.*Sorry, I cannot"):
        archive_middle(MIDDLE, _Archivist(text="Sorry, I cannot produce JSON."), REF, run_dir, 0)
