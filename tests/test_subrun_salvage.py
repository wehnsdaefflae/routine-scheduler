"""F732: a RESUMED run must not lose the children an earlier leg started."""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace

from rsched.engine.background.calls import BackgroundCalls
from rsched.engine.children import subruns
from rsched.engine.observations.children import children


def _ctx(run_dir):
    return SimpleNamespace(run_dir=run_dir, root_run_dir=run_dir, turn=0)


def _mgr(run_dir):
    loop = SimpleNamespace(ctx=_ctx(run_dir))
    loop.background = BackgroundCalls(loop)
    return subruns.SubrunManager(loop)


def _child_dir(run_dir, n, *, label="worker", workflow="general-task", artifacts=()):
    d = run_dir / "sub" / str(n)
    d.mkdir(parents=True)
    (d / "instruction.md").write_text(f"brief for {label}\n")
    # the shapes a real spawn leaves: the child's header names no label, its parent's event does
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


# -- the salvage itself ----------------------------------------------------------------


def test_a_resumed_leg_sees_the_children_on_disk(tmp_path):
    """The defect: four children spawned, the run resumed, and `subruns` answered
    'no sub-workflows spawned this run' over seven directories on disk."""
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
    mgr.subruns[1] = SimpleNamespace(
        n=1, label="live", workflow="general-task", mode="parallel",
        done=threading.Event(), status="running", summary="",
        ctx=SimpleNamespace(turn=7), started_mono=0.0, ended_mono=3.0)
    rows = mgr.status_table()["rows"]
    assert len(rows) == 1
    assert rows[0]["label"] == "live"
    assert rows[0]["turns"] == 7
    # `dir`/`artifacts` are orphan-only: a live child's hand-back arrives by itself.
    assert "dir" not in rows[0]


def test_live_and_orphaned_children_are_ordered_by_number(tmp_path):
    for n in (1, 2):
        _child_dir(tmp_path, n)
    mgr = _mgr(tmp_path)
    mgr.subruns[3] = SimpleNamespace(
        n=3, label="live", workflow="general-task", mode="parallel",
        done=threading.Event(), status="running", summary="",
        ctx=SimpleNamespace(turn=1), started_mono=0.0, ended_mono=1.0)
    assert [r["n"] for r in mgr.status_table()["rows"]] == [1, 2, 3]


def test_no_directory_and_no_live_child_is_the_genuine_empty_case(tmp_path):
    table = _mgr(tmp_path).status_table()
    assert table["count"] == 0
    assert table["rows"] == []


# -- the prose a run actually reads ---------------------------------------------------


def test_the_empty_sentence_no_longer_claims_none_were_spawned(tmp_path):
    """'no sub-workflows spawned this run' is a CLAIM about history that a fresh leg cannot
    make. The replacement scopes itself to this leg and names the reason."""
    text = children({"kind": "children", "count": 0, "rows": []})
    assert "no sub-workflows spawned this run" not in text
    assert "this leg" in text.lower()


def test_an_orphaned_row_renders_its_directory(tmp_path):
    text = children({"kind": "children", "count": 1, "rows": [
        {"n": 2, "label": "worker", "workflow": "general-task", "mode": "parallel",
         "state": "orphaned-by-resume", "turns": 0, "elapsed_s": 0.0, "summary_head": "",
         "dir": "/runs/x/sub/2", "artifacts": ["report.md"]}]})
    assert "orphaned-by-resume" in text
    assert "/runs/x/sub/2" in text
    assert "report.md" in text


# -- addressing an orphan ------------------------------------------------------------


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
