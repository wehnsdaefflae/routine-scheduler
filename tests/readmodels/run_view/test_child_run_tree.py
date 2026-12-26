"""The tree of a run's child runs, rebuilt from the transcripts of each level: what became of one, how far
a running one is, and the parent's turn that started it."""

from rsched.readmodels.run_view.subruntree import build_tree
from rsched.runs.transcript import Transcript


def _level(run_dir, *events: tuple[str, dict]) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    t = Transcript(run_dir / "transcript.jsonl")
    for kind, payload in events:
        t.event(kind, payload, **({"turn": payload["turn"]} if "turn" in payload else {}))
    t.close()


def _start(n: int, mode: str = "sequential", **fields) -> tuple[str, dict]:
    return "child_start", {"n": n, "label": f"child {n}", "workflow": "general-task",
                           "mode": mode, "depth": 1, **fields}


def _action(turn: int) -> tuple[str, dict]:
    return "assistant_action", {"kind": "child", "turn": turn}


def test_a_finished_child_run_keeps_its_end_and_a_running_one_is_read_live(tmp_path):
    """The end is the parent's record; the turns so far come out of the child run's own transcript, and
    its own child runs nest below it."""
    _level(tmp_path, _start(1, budget={"turns": 8, "tokens": -1}),
           ("child_end", {"n": 1, "mode": "sequential", "status": "ok", "turns": 5,
                          "usage": {"in": 100, "out": 40}, "summary": "did it"}),
           _start(2, "parallel", budget={"turns": 4}))
    _level(tmp_path / "sub" / "2", _action(3), _start(3, depth=2, budget={"turns": 2}))
    ended, running = build_tree(tmp_path)
    assert (ended["n"], ended["mode"], ended["state"]) == (1, "sequential", "ok")
    assert (ended["turns"], ended["budget"]["turns"]) == (5, 8)
    assert (running["n"], running["mode"], running["state"]) == (2, "parallel", "running")
    assert running["turns"] == 3
    [grandchild] = running["children"]
    assert (grandchild["n"], grandchild["label"]) == (3, "child 3")


def test_a_run_that_started_none_has_an_empty_tree(tmp_path):
    """No row at all."""
    _level(tmp_path)
    assert build_tree(tmp_path) == []


def test_a_deep_tree_is_shown_to_its_last_level(tmp_path):
    """How deep child runs may go is the operator's to set, so the view has no depth of its own."""
    level = tmp_path
    for n in range(1, 13):
        _level(level, _start(n))
        level = level / "sub" / str(n)
    depth, nodes = 0, build_tree(tmp_path)
    while nodes:
        depth, nodes = depth + 1, nodes[0]["children"]
    assert depth == 12


def test_a_child_run_links_to_the_parents_turn_that_started_it(tmp_path):
    """Its start is recorded without a turn, as an effect of the action before it; one started before
    any numbered action, by a resumed run, has none rather than a wrong one."""
    _level(tmp_path, _start(1), _action(2), _start(2, "parallel"), _action(5), _start(3),
           ("child_end", {"n": 3, "status": "ok", "turns": 3, "summary": "did it"}))
    assert [(n["n"], n["start_turn"]) for n in build_tree(tmp_path)] == [(1, None), (2, 2), (3, 5)]
