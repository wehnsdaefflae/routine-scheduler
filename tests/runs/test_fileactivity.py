"""Which files a run touched, per path: read, written, edited or failed, its child runs' included."""

from __future__ import annotations

from conversation_events import write_events
from rsched.runs.fileactivity import file_activity


def test_every_touch_of_a_path_adds_to_its_one_row(tmp_path):
    """Rows stand in first-touched order. A failed touch is an error, not an operation, and a
    person's slash command counts like any other touch.
    """
    write_events(tmp_path, [
        {"type": "header", "payload": {}},
        {"type": "assistant_action", "turn": 1, "payload": {"kind": "read_file"}},
        {"type": "observation", "turn": 1,
         "payload": {"kind": "read_file", "path": "state/notes.md", "content": "x"}},
        {"type": "observation", "turn": 2,
         "payload": {"kind": "read_file", "files": [
             {"path": "state/notes.md", "content": "x"},
             {"path": "missing.md", "error": "no such file"}]}},
        {"type": "observation", "turn": 3,
         "payload": {"kind": "write_file", "path": "artifacts/report.html", "bytes": 120}},
        {"type": "observation", "turn": 4,
         "payload": {"kind": "edit_file", "path": "artifacts/report.html", "replacements": 1}},
        {"type": "observation", "turn": 5,
         "payload": {"kind": "view_image", "files": [{"path": "shot.png"}]}},
        {"type": "observation",
         "payload": {"kind": "write_file", "path": "artifacts/report.html", "bytes": 30,
                     "user_command": True}},
        {"type": "observation", "turn": 6,
         "payload": {"kind": "write_file", "path": "routine.yaml",
                     "error": "routine.yaml is never writable"}},
        {"type": "observation", "turn": 7, "payload": {"kind": "util", "name": "gu", "exit": 0}},
    ])
    assert file_activity(tmp_path) == [
        {"path": "state/notes.md", "reads": 2, "writes": 0, "edits": 0, "bytes": 0,
         "errors": 0, "sub": False, "bases": [""]},
        {"path": "missing.md", "reads": 0, "writes": 0, "edits": 0, "bytes": 0,
         "errors": 1, "sub": False, "bases": [""]},
        {"path": "artifacts/report.html", "reads": 0, "writes": 2, "edits": 1, "bytes": 150,
         "errors": 0, "sub": False, "bases": [""]},
        {"path": "shot.png", "reads": 1, "writes": 0, "edits": 0, "bytes": 0,
         "errors": 0, "sub": False, "bases": [""]},
        {"path": "routine.yaml", "reads": 0, "writes": 0, "edits": 0, "bytes": 0,
         "errors": 1, "sub": False, "bases": [""]},
    ]


def test_a_child_runs_touches_join_its_parents_rows(tmp_path):
    """At every depth, flagged `sub`. A path the parent touched too keeps one row, and `bases`
    names each run directory it was touched under: the file server resolves a child's relative
    path there, not in the parent's directory.
    """
    write_events(tmp_path, [
        {"type": "observation", "turn": 1,
         "payload": {"kind": "write_file", "path": "state/shared.md", "bytes": 10}},
    ])
    write_events(tmp_path / "sub" / "1", [
        {"type": "observation", "turn": 1,
         "payload": {"kind": "write_file", "path": "state/shared.md", "bytes": 5}},
        {"type": "observation", "turn": 2,
         "payload": {"kind": "read_file", "path": "docs/child-only.md", "content": "y"}},
    ])
    write_events(tmp_path / "sub" / "1" / "sub" / "1", [
        {"type": "observation", "turn": 1,
         "payload": {"kind": "edit_file", "path": "deep.md", "replacements": 2}},
    ])
    assert file_activity(tmp_path) == [
        {"path": "state/shared.md", "reads": 0, "writes": 2, "edits": 0, "bytes": 15,
         "errors": 0, "sub": True, "bases": ["", "sub/1"]},
        {"path": "docs/child-only.md", "reads": 1, "writes": 0, "edits": 0, "bytes": 0,
         "errors": 0, "sub": True, "bases": ["sub/1"]},
        {"path": "deep.md", "reads": 0, "writes": 0, "edits": 1, "bytes": 0,
         "errors": 0, "sub": True, "bases": ["sub/1/sub/1"]},
    ]


def test_children_are_read_in_the_order_they_were_created(tmp_path):
    """`sub/<n>/` counts across the whole tree, and as text 10 sorts before 2."""
    write_events(tmp_path, [])
    for n in (2, 10):
        write_events(tmp_path / "sub" / str(n), [
            {"type": "observation", "turn": 1,
             "payload": {"kind": "write_file", "path": f"out/child-{n}.md", "bytes": 1}}])
    assert [r["path"] for r in file_activity(tmp_path)] == ["out/child-2.md", "out/child-10.md"]


def test_a_run_with_no_transcript_touched_nothing(tmp_path):
    assert file_activity(tmp_path) == []
