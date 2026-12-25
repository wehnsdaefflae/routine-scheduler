"""The recursive child-run tree (readmodels/run_view/subruntree.py): reconstruct a run's children from the
on-disk sub/ transcripts, with live stats for running nodes and nested grandchildren."""

from rsched.readmodels.run_view.subruntree import build_tree
from rsched.runs.transcript import Transcript


def test_build_tree_reconstructs_recursive_children(tmp_path):
    run = tmp_path / "runs" / "T"
    run.mkdir(parents=True)
    t = Transcript(run / "transcript.jsonl")
    t.event("child_start", {"n": 1, "label": "seq1", "workflow": "general-task",
                             "mode": "sequential", "depth": 1, "budget": {"turns": 8, "tokens": -1}})
    t.event("child_end", {"n": 1, "label": "seq1", "workflow": "general-task", "mode": "sequential",
                           "status": "ok", "turns": 5, "usage": {"in": 100, "out": 40},
                           "summary": "did it"})
    t.event("child_start", {"n": 2, "label": "par1", "workflow": "general-task",
                             "mode": "parallel", "depth": 1, "budget": {"turns": 4}})
    t.close()
    # a running child (#2) with its OWN running grandchild (#3)
    (run / "sub" / "2").mkdir(parents=True)
    ct = Transcript(run / "sub" / "2" / "transcript.jsonl")
    ct.event("assistant_action", {"kind": "util", "name": "x"}, turn=3, usage={"in": 20, "out": 10})
    ct.event("child_start", {"n": 3, "label": "grand", "workflow": "general-task",
                              "mode": "sequential", "depth": 2, "budget": {"turns": 2}})
    ct.close()

    tree = build_tree(run)
    assert [n["n"] for n in tree] == [1, 2]
    # a finished sequential subtask carries its final state + budget from the end event
    assert tree[0]["mode"] == "sequential" and tree[0]["state"] == "ok"
    assert tree[0]["turns"] == 5 and tree[0]["budget"]["turns"] == 8
    # a running parallel child gets LIVE turns summed from its own transcript
    assert tree[1]["mode"] == "parallel" and tree[1]["state"] == "running" and tree[1]["turns"] == 3
    # recursion: the running child's own child appears nested
    assert [c["n"] for c in tree[1]["children"]] == [3]
    assert tree[1]["children"][0]["label"] == "grand" and tree[1]["children"][0]["mode"] == "sequential"


def test_build_tree_empty_when_no_children(tmp_path):
    run = tmp_path / "runs" / "T"
    run.mkdir(parents=True)
    Transcript(run / "transcript.jsonl").close()
    assert build_tree(run) == []


def test_a_deep_tree_is_shown_to_its_last_level(tmp_path):
    """`max_child_depth` is the operator's to set, so the view draws whatever was started rather
    than ending at a depth of its own."""
    level = tmp_path / "runs" / "T"
    for n in range(1, 13):
        level.mkdir(parents=True)
        t = Transcript(level / "transcript.jsonl")
        t.event("child_start", {"n": n, "label": f"level {n}", "mode": "sequential"})
        t.close()
        level = level / "sub" / str(n)

    depth, nodes = 0, build_tree(tmp_path / "runs" / "T")
    while nodes:
        depth, nodes = depth + 1, nodes[0]["children"]
    assert depth == 12
