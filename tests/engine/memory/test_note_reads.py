"""Which notes a routine's runs read is counted beside the notes, and so is every note a run was
pointed at and whether it followed the pointer: the figures that say if the notebook is used."""

from __future__ import annotations

import json
from types import SimpleNamespace

from helpers import server_for
from rsched.engine.loop.runtime import run_routine
from rsched.engine.memory import notereads
from scripted_endpoint import finish


def _notes(routine_dir) -> dict:
    return json.loads((routine_dir / ".memory" / notereads.SIDECAR).read_text(encoding="utf-8"))


def _close(routine_dir, *, read=(), pointed=()) -> None:
    """One run's close-out, having read and been pointed at these notes."""
    notereads.record(SimpleNamespace(routine=SimpleNamespace(dir=routine_dir),
                                     notes_read=set(read), notes_pointed=set(pointed)))


def _notebook(routine_dir, *names) -> None:
    (routine_dir / ".memory").mkdir()
    for name in names:
        (routine_dir / ".memory" / f"{name}.md").write_text(f"{name}\n", encoding="utf-8")


def test_reads_are_counted_per_run_and_the_unread_notes_named(make_routine, scripted):
    """A note is unread only once it has been there for as many runs as are asked about."""
    d = make_routine(slug="reader")
    _notebook(d, "used", "unused")
    for n in range(3):
        scripted([{"say": "Consulting.", "kind": "memory_read", "name": "used"}, finish()])
        run_routine(d, server_for(d), run_ts=f"2026110{n + 1}-070000")
    data = _notes(d)
    assert data["runs"] == 3
    assert data["notes"]["used"] == {"first_run": 1, "last_read_run": 3, "reads": 3}
    assert data["notes"]["unused"]["reads"] == 0
    assert notereads.unread(d / ".memory", runs=2) == ["unused"]
    assert notereads.unread(d / ".memory", runs=3) == []


def test_a_pointer_and_whether_it_was_followed_add_up_over_the_runs(tmp_path):
    """A note that was read without being pointed at is no follow, and carries no such count
    (D260)."""
    _notebook(tmp_path, "followed", "ignored", "found")
    _close(tmp_path, read={"followed", "found"}, pointed={"followed", "ignored"})
    _close(tmp_path, pointed={"followed"})
    notes = _notes(tmp_path)["notes"]
    assert {name: (row.get("pointed", 0), row.get("pointed_read", 0))
            for name, row in notes.items()} == {
        "followed": (2, 1), "ignored": (1, 0), "found": (0, 0)}


def test_a_run_that_was_pointed_at_nothing_still_counts(tmp_path):
    """Its notes are known, and unread."""
    _notebook(tmp_path, "a-note")
    _close(tmp_path)
    assert _notes(tmp_path)["runs"] == 1
    assert notereads.unread(tmp_path / ".memory", runs=0) == ["a-note"]
