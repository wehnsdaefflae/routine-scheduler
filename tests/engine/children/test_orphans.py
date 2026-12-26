"""The children an EARLIER LEG of a run started. A child is a thread, so a resumed leg has none of
them; what each left is read from its directory, told apart from a live or finished child, and
never promised back."""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace

from rsched.engine.background.calls import BackgroundCalls
from rsched.engine.children import manager, orphans
from rsched.engine.observations.children import children


def _ctx(run_dir):
    return SimpleNamespace(run_dir=run_dir, root_run_dir=run_dir, turn=0)


def _mgr(run_dir):
    loop = SimpleNamespace(ctx=_ctx(run_dir))
    loop.background = BackgroundCalls(loop)
    return manager.ChildRuns(loop)


def _child_dir(run_dir, n, *, label="worker", workflow="general-task", artifacts=()):
    """A child's directory as an earlier leg left it, and the parent's own event naming it."""
    d = run_dir / "sub" / str(n)
    d.mkdir(parents=True)
    (d / "instruction.md").write_text(f"brief for {label}\n")
    # the child's header names no label; its parent's event does
    (d / "transcript.jsonl").write_text(json.dumps(
        {"type": "header", "workflow": {"slug": workflow, "commit": "", "version": 0}}) + "\n")
    with (run_dir / "transcript.jsonl").open("a") as fh:
        fh.write(json.dumps({"type": "child_start", "payload": {
            "n": n, "label": label, "workflow": workflow}}) + "\n")
    if artifacts:
        (d / "artifacts").mkdir()
        for name in artifacts:
            (d / "artifacts" / name).write_text("handed back\n")
    return d


def test_a_resumed_leg_sees_the_children_on_disk(tmp_path):
    """A resumed leg holds no thread, so it lists its children from their directories
    instead of answering that there are none."""
    for n in (1, 2, 3):
        _child_dir(tmp_path, n)
    table = _mgr(tmp_path).status_table()
    assert table["count"] == 3
    assert [r["n"] for r in table["rows"]] == [1, 2, 3]
    assert all(r["state"] == "orphaned-by-resume" for r in table["rows"])


def test_an_orphaned_row_names_its_directory(tmp_path):
    """Salvage means the parent can GO AND LOOK: the row carries the path."""
    _child_dir(tmp_path, 1, artifacts=("report.md",))
    row = _mgr(tmp_path).status_table()["rows"][0]
    assert row["dir"].endswith("sub/1")
    assert row["artifacts"] == ["report.md"]


def test_an_orphaned_row_carries_the_name_its_parent_gave_it(tmp_path):
    """The label is how the parent recognises the work; only its own `child_start` records it."""
    _child_dir(tmp_path, 1, label="survey", workflow="maintain-a-codebase")
    _child_dir(tmp_path, 2, label="build")
    rows = _mgr(tmp_path).status_table()["rows"]
    assert [(r["label"], r["workflow"]) for r in rows] == [
        ("survey", "maintain-a-codebase"), ("build", "general-task")]


def test_a_live_child_is_not_duplicated_by_its_own_directory(tmp_path):
    """A running child HAS a directory; it must be reported once, from the live registry."""
    _child_dir(tmp_path, 1)
    mgr = _mgr(tmp_path)
    mgr.children[1] = SimpleNamespace(
        n=1, label="live", workflow="general-task", mode="parallel",
        done=threading.Event(), status="running", summary="",
        ctx=SimpleNamespace(turn=7), started_mono=0.0, ended_mono=3.0)
    rows = mgr.status_table()["rows"]
    assert len(rows) == 1
    assert rows[0]["label"] == "live"
    assert rows[0]["turns"] == 7
    # `dir`/`artifacts` are orphan-only: a live child's hand-back arrives by itself.
    assert "dir" not in rows[0]


def test_a_finished_child_is_told_apart_from_an_orphan(tmp_path):
    """Both have a directory and no running thread. The finished one's state is its own status
    and its hand-back was already copied; the orphan's is its own word, never a status a child
    can end with, and points at its directory."""
    for n in (1, 2):
        _child_dir(tmp_path, n, artifacts=("report.md",))
    mgr = _mgr(tmp_path)
    done = threading.Event()
    done.set()
    mgr.children[2] = SimpleNamespace(
        n=2, label="done", workflow="general-task", mode="parallel", done=done, status="ok",
        summary="handed back", ctx=SimpleNamespace(turn=4), started_mono=0.0, ended_mono=2.0)
    orphan, finished = mgr.status_table()["rows"]
    assert (orphan["state"], finished["state"]) == ("orphaned-by-resume", "ok")
    assert "dir" in orphan and "dir" not in finished
    assert mgr.kill(2) == {"kind": "kill", "n": 2, "already_finished": True, "status": "ok"}
    shown = children(mgr.status_table())
    assert shown.count("started by an EARLIER LEG") == 1


def test_live_and_orphaned_children_are_ordered_by_number(tmp_path):
    for n in (1, 2):
        _child_dir(tmp_path, n)
    mgr = _mgr(tmp_path)
    mgr.children[3] = SimpleNamespace(
        n=3, label="live", workflow="general-task", mode="parallel",
        done=threading.Event(), status="running", summary="",
        ctx=SimpleNamespace(turn=1), started_mono=0.0, ended_mono=1.0)
    assert [r["n"] for r in mgr.status_table()["rows"]] == [1, 2, 3]


def test_no_directory_and_no_live_child_is_the_genuine_empty_case(tmp_path):
    table = _mgr(tmp_path).status_table()
    assert table["count"] == 0
    assert table["rows"] == []


def test_the_empty_table_speaks_for_this_leg_only():
    """Whether the RUN ever started a child is a claim about history a fresh leg cannot
    make, so the sentence scopes itself to this leg."""
    text = children({"kind": "children", "count": 0, "rows": []})
    assert "this leg" in text.lower()


def test_an_orphaned_row_renders_its_directory():
    text = children({"kind": "children", "count": 1, "rows": [
        {"n": 2, "label": "worker", "workflow": "general-task", "mode": "parallel",
         "state": "orphaned-by-resume", "turns": 0, "elapsed_s": 0.0, "summary_head": "",
         "dir": "/runs/x/sub/2", "artifacts": ["report.md"]}]})
    assert "orphaned-by-resume" in text
    assert "/runs/x/sub/2" in text
    assert "report.md" in text


def test_wait_refuses_an_orphaned_child_with_the_reason(tmp_path):
    _child_dir(tmp_path, 1)
    err = _mgr(tmp_path).wait({"n": 1}, poll_s=0.01, aborted=lambda: False)["error"]
    assert "EARLIER LEG" in err
    assert "sub/1" in err


def test_kill_refuses_an_orphaned_child_with_the_reason(tmp_path):
    _child_dir(tmp_path, 1)
    err = _mgr(tmp_path).kill(1)["error"]
    assert "EARLIER LEG" in err


def test_wait_with_nothing_in_flight_keeps_a_plain_error(tmp_path):
    # no child AND no background call (a background call alone is waited for — children/wait.py)
    err = _mgr(tmp_path).wait({}, poll_s=0.01, aborted=lambda: False)["error"]
    assert "nothing to wait for" in err and "no child runs" in err


def _dead_child(run_dir, n, *, label="worker", mode="parallel", workflow="general-task",
                turns=0, brief=True, artifacts=()):
    """A child directory exactly as an earlier leg left it, with `brief=False` for one
    killed before its brief landed."""
    d = run_dir / "sub" / str(n)
    d.mkdir(parents=True)
    if brief:
        (d / "instruction.md").write_text(f"the original brief for {label}\n", encoding="utf-8")
    rows = [{"type": "run_started", "label": label, "workflow": workflow}]
    rows += [{"type": "action", "turn": t, "payload": {}} for t in range(1, turns + 1)]
    (d / "transcript.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    if artifacts:
        (d / "artifacts").mkdir()
        for name in artifacts:
            (d / "artifacts" / name).write_text("handed back\n", encoding="utf-8")
    return d


def _orphan(n, *, label="worker", mode="parallel", workflow="general-task"):
    """One row as `history.orphaned_children` hands it to boot."""
    return {"n": n, "label": label, "mode": mode, "workflow": workflow}


def test_the_resume_note_says_the_work_is_not_gone(tmp_path):
    """The work is on disk, so the note never sends the leg to start it over."""
    _dead_child(tmp_path, 1, turns=42, artifacts=("F700.md",))
    note = orphans.resume_note(tmp_path, [_orphan(1)])
    assert "lost" not in note and "Re-issue" not in note
    assert "NOT gone" in note


def test_the_note_names_the_directory_and_the_hand_back(tmp_path):
    """Salvage means the leg can GO AND LOOK without searching the runs tree."""
    d = _dead_child(tmp_path, 2, label="builder", turns=37, artifacts=("F700.md", "notes.md"))
    note = orphans.resume_note(tmp_path, [_orphan(2, label="builder")])
    assert str(d) in note
    assert "F700.md" in note and "notes.md" in note
    assert "'builder'" in note
    assert "turn 37" in note          # how much work died with it, from its own transcript


def test_a_child_that_handed_nothing_back_says_so_rather_than_implying_files(tmp_path):
    _dead_child(tmp_path, 1, turns=3)
    note = orphans.resume_note(tmp_path, [_orphan(1)])
    assert "nothing in artifacts/" in note


def test_the_note_offers_the_original_brief_for_a_re_brief(tmp_path):
    """The brief outlives the leg that wrote it, so the note points at the actual file."""
    d = _dead_child(tmp_path, 1, turns=9)
    note = orphans.resume_note(tmp_path, [_orphan(1)])
    assert str(d / "instruction.md") in note
    assert "ORIGINAL BRIEF" in note
    assert "RE-BRIEF" in note


def test_no_brief_on_disk_is_never_promised(tmp_path):
    """A failed salvage must not read as a successful one. A child killed before its brief
    landed has nothing to carry forward, and the note must not offer it."""
    _dead_child(tmp_path, 1, brief=False, turns=1)
    note = orphans.resume_note(tmp_path, [_orphan(1)])
    assert "ORIGINAL BRIEF" not in note
    assert "instruction.md" not in note
    assert str(tmp_path / "sub" / "1") in note     # the directory is still named


def test_the_note_rules_re_adoption_out_with_the_reason(tmp_path):
    """A leg told only that its child died goes looking for a way to pick it back up. There
    is none: the child was a thread of a process that is gone."""
    _dead_child(tmp_path, 1, turns=5)
    note = orphans.resume_note(tmp_path, [_orphan(1)])
    assert "RE-ADOPT" in note
    assert "THREAD" in note
    assert "wait" in note and "kill" in note


def test_every_dead_child_gets_its_own_line(tmp_path):
    """A note that named one of two dead children would be half a salvage."""
    _dead_child(tmp_path, 1, label="f700", turns=120, artifacts=("F700.md",))
    _dead_child(tmp_path, 2, label="f732", mode="sequential", turns=88)
    note = orphans.resume_note(tmp_path, [_orphan(1, label="f700"),
                                             _orphan(2, label="f732", mode="sequential")])
    assert "'f700'" in note and "'f732'" in note
    assert "turn 120" in note and "turn 88" in note
    assert "sequential" in note


def test_no_orphans_is_no_note(tmp_path):
    """A leg whose children all finished must not read a salvage paragraph about nothing."""
    assert orphans.resume_note(tmp_path, []) == ""


def test_a_missing_directory_does_not_crash_the_boot(tmp_path):
    """The orphan list comes from the TRANSCRIPT, so a row can name a directory that is not
    there (a pruned run dir). Boot must still compose its note — a diagnostic that can stop a
    resume is worse than the gap it reports."""
    note = orphans.resume_note(tmp_path, [_orphan(7)])
    assert "#7" in note
    assert "turn 0" in note           # unknown, stated rather than invented
    assert "ORIGINAL BRIEF" not in note
