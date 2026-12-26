"""`notes-outgrew-memory`: the pre-finish check that fires when a routine's notes have outgrown its
notebook, what keeps it off a healthy one, and what the seed rule's line then tells the run."""

from __future__ import annotations

import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from rsched.engine.assists.notebook import INDEX_BOUND, NOTE_BACKLOG
from rsched.engine.assists.predicates import PREDICATES, Situation
from servers import LIBRARY_SEED

PREDICATE = "notes-outgrew-memory"


def _notes(root: Path, lines: int, *, day: str = "20261206") -> None:
    """`lines` stamped note lines, in the shape `notes.append_line` writes them."""
    path = root / "state" / "notes.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(f"- [{day}-{(i // 60) % 24:02d}{i % 60:02d}00 · turn {i} · — · util x] "
                   f"finding {i}\n" for i in range(1, lines + 1))
    path.write_text("# Notes\n\n" + body, encoding="utf-8")


def _memory(root: Path, notes: int, *, written: str | None = None) -> None:
    """A `.memory/` notebook with `notes` notes and the engine-owned one-line-per-note INDEX."""
    mem = root / ".memory"
    mem.mkdir(parents=True, exist_ok=True)
    (mem / "INDEX.md").write_text(
        "".join(f"- topic-{i}.md: what topic {i} holds\n" for i in range(notes)),
        encoding="utf-8")
    for i in range(notes):
        (mem / f"topic-{i}.md").write_text(f"# topic {i}\n", encoding="utf-8")
    if written is not None:
        # the same local-wall-clock scale the predicate reads a run id back on
        stamp = time.mktime(time.strptime(written, "%Y%m%d-%H%M%S"))
        for path in mem.glob("*.md"):
            os.utime(path, (stamp, stamp))


def _situation(root: Path, *, kinds: tuple[str, ...] = ()) -> Situation:
    records = [{"turn": n, "kind": kind, "brief": "", "say": ""}
               for n, kind in enumerate(kinds, start=1)]
    ctx = SimpleNamespace(routine=SimpleNamespace(dir=root))
    return Situation(loop=SimpleNamespace(ctx=ctx, turn_records=records))


def _check(root: Path, **over) -> bool:
    return PREDICATES[PREDICATE].check(_situation(root, **over))


@pytest.mark.parametrize(("lines", "fires"), [(NOTE_BACKLOG, True), (NOTE_BACKLOG - 1, False)])
def test_a_note_backlog_since_the_last_memory_write_fires(tmp_path, lines, fires):
    """Enough stamped note lines newer than the newest memory note, and not one line fewer."""
    _memory(tmp_path, 3, written="20261101-090000")
    _notes(tmp_path, lines, day="20261206")
    assert _check(tmp_path) is fires


def test_note_lines_older_than_the_last_memory_write_are_already_consolidated(tmp_path):
    """The run that promoted them is not nagged about them: a big notes file is not by
    itself a backlog."""
    _notes(tmp_path, NOTE_BACKLOG * 3, day="20261001")
    _memory(tmp_path, 3, written="20261201-090000")
    assert _check(tmp_path) is False


def test_an_overgrown_memory_index_fires_on_its_own(tmp_path):
    """A catalogue longer than a run reads needs merging whatever the notes do."""
    _memory(tmp_path, INDEX_BOUND + 1, written="20261205-090000")
    _notes(tmp_path, 2, day="20261206")
    assert _check(tmp_path) is True
    _memory(tmp_path, INDEX_BOUND, written="20261205-090000")
    assert _check(tmp_path) is False


def test_a_healthy_notebook_never_sees_it(tmp_path):
    """A routine with a few notes and nothing unconsolidated is left alone."""
    _notes(tmp_path, 100, day="20261001")
    _memory(tmp_path, 9, written="20261201-090000")
    assert _check(tmp_path) is False


def test_a_notebook_with_no_notes_at_all_counts_every_note_line(tmp_path):
    """With no memory note to date the backlog against, every stamped line is
    unconsolidated."""
    _notes(tmp_path, NOTE_BACKLOG, day="20261206")
    (tmp_path / ".memory").mkdir()
    assert _check(tmp_path) is True
    _notes(tmp_path, NOTE_BACKLOG - 1, day="20261206")
    assert _check(tmp_path) is False


def test_a_run_that_already_consolidated_is_left_alone(tmp_path):
    """A run that did what the line asks must not be nagged for it: that teaches it to
    dismiss the layer."""
    _memory(tmp_path, INDEX_BOUND + 10, written="20261101-090000")
    _notes(tmp_path, NOTE_BACKLOG * 2, day="20261206")
    assert _check(tmp_path) is True
    assert _check(tmp_path, kinds=("read_file", "memory_write", "write_file")) is False


def test_other_actions_do_not_silence_it(tmp_path):
    """Only a `memory_write` consolidates; a note or a file write is what made the backlog."""
    _memory(tmp_path, INDEX_BOUND + 10, written="20261101-090000")
    _notes(tmp_path, 1, day="20261206")
    assert _check(tmp_path, kinds=("write_file", "memory_read", "finish")) is True


def test_missing_stores_are_not_a_fire(tmp_path):
    """A routine with neither store has nothing to promote."""
    assert _check(tmp_path) is False


def test_a_run_with_an_open_job_is_read_in_the_jobs_workspace(tmp_path):
    """Both stores hang off the working directory, which is an open job's workspace and not
    the routine's own directory."""
    job = tmp_path / "job"
    _memory(job, INDEX_BOUND + 5, written="20261201-090000")
    _memory(tmp_path, 1, written="20261201-090000")
    ctx = SimpleNamespace(routine=SimpleNamespace(dir=tmp_path), job_dir=job)
    situation = Situation(loop=SimpleNamespace(ctx=ctx, turn_records=[]))
    assert PREDICATES[PREDICATE].check(situation) is True


def test_the_seed_rules_line_says_what_to_do_and_names_no_tooling():
    """The line is authored in the rule's own voice: promote, merge, date, delete, and no flag or
    file name."""
    text = (LIBRARY_SEED / "rules" / "decision-record.md").read_text(encoding="utf-8")
    [entry] = [a for a in yaml.safe_load(text.split("---")[1])["assists"]
               if a["predicate"] == PREDICATE]
    assert entry["moment"] == "pre-finish" and entry["payload"] == "remind"
    line = entry["line"].lower()
    assert all(word in line for word in ("promote", "merge", "date", "delete")), line
    assert not [f for f in ("--", "notes.md", "index.md", ".memory/") if f in line]
