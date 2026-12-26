"""What a child run hands back: its files land under one directory per child, named by path, and
every reporter of an exit words it the same way."""

from __future__ import annotations

from rsched.engine.children import child
from rsched.engine.loop import feeds
from rsched.engine.observations.render import format_observation
from rsched.runs import handback


def test_the_landing_dir_is_namespaced_per_child():
    """Concurrent siblings must not overwrite each other's deliverables, and the path must be
    stable enough for a parent to name it in later work."""
    assert handback.dirname(handback.SUB, 3) == "artifacts/from-sub-3"
    assert handback.dirname(handback.SUB, 1) != handback.dirname(handback.SUB, 2)
    assert handback.dirname(handback.SUB, 1).startswith(handback.SUBDIR + "/")


def test_every_handback_noun_is_spelled_here_and_only_here():
    """One module owns the hand-back, so it knows all three landing places: a child run's, a
    detached task's and a conversation branch's."""
    assert handback.dirname(handback.BACKGROUND, "bg-7") == "artifacts/from-bg-bg-7"
    assert handback.dirname(handback.BRANCH, "c-p-b1") == (
        "artifacts/from-branch-c-p-b1")


def test_collect_copies_and_names_what_landed(tmp_path):
    """The hand-back is PATHS, never a count: a parent told only how many files were copied
    has to list a directory to learn what it was given."""
    src, parent = tmp_path / "kid" / "artifacts", tmp_path / "parent"
    src.mkdir(parents=True)
    (src / "out.csv").write_text("a,b\n", encoding="utf-8")
    (src / "deep").mkdir()
    (src / "deep" / "notes.md").write_text("x", encoding="utf-8")
    (parent / "artifacts").mkdir(parents=True)
    (parent / "artifacts" / "mine.md").write_text("the parent's own", encoding="utf-8")

    paths = handback.collect(src, parent, handback.SUB, 2)
    assert paths == ("artifacts/from-sub-2/deep/notes.md", "artifacts/from-sub-2/out.csv")
    assert (parent / "artifacts" / "from-sub-2" / "out.csv").is_file()
    assert (parent / "artifacts" / "mine.md").is_file()    # never clobbers the parent's own
    # a child that wrote nothing hands back only its summary
    assert handback.collect(tmp_path / "nothing", parent, handback.SUB, 3) == ()


def test_a_child_hands_back_what_it_wrote_not_what_the_slot_accumulated(tmp_path):
    """The landing directory carries the child's NUMBER, not its run, so an earlier run's
    child of the same number left files there. Only what THIS child wrote is named, and the
    older files stay."""
    src, parent = tmp_path / "kid" / "artifacts", tmp_path / "parent"
    src.mkdir(parents=True)
    (src / "verdict.md").write_text("what this child found", encoding="utf-8")
    (src / "deep").mkdir()
    (src / "deep" / "data.json").write_text("{}", encoding="utf-8")
    # what earlier runs' child #1 left in the very same slot
    slot = parent / "artifacts" / "from-sub-1"
    (slot / "old" / "deeper").mkdir(parents=True)
    (slot / "stale-sweep.md").write_text("from an earlier run", encoding="utf-8")
    (slot / "old" / "deeper" / "ancient.json").write_text("{}", encoding="utf-8")

    paths = handback.collect(src, parent, handback.SUB, 1)

    assert paths == ("artifacts/from-sub-1/deep/data.json",
                     "artifacts/from-sub-1/verdict.md")
    # the older files are NOT removed — another run's deliverables are not this run's to delete
    assert (slot / "stale-sweep.md").is_file()
    assert (slot / "old" / "deeper" / "ancient.json").is_file()
    # and what this child wrote did land
    assert (slot / "verdict.md").is_file()


def test_one_finished_headline_for_every_mode():
    """One headline announces every exit, with the mode named inside it; only the follow-on
    instruction differs, because only that genuinely differs."""
    kw = {"n": 1, "label": "draft", "workflow": "general-task", "status": "ok",
          "turns": 4, "summary": "did the thing"}
    par = feeds.child_finished_message(mode=child.PARALLEL, **kw)
    seq = feeds.child_finished_message(mode=child.SEQUENTIAL, **kw)
    for msg, mode in ((par, child.PARALLEL), (seq, child.SEQUENTIAL)):
        assert msg.startswith("CHILD RUN FINISHED (" + child.mode_noun(mode) + ")")
        assert "#1 'draft' (pattern general-task, status ok, 4 turns)" in msg
        assert "did the thing" in msg
    # only the follow-on instruction differs, because only that genuinely differs
    assert "Fold this result into your next child run's brief" in seq
    assert "Fold this result" not in par


def test_finished_headline_names_what_the_child_handed_back():
    """The announcement names each collected path, so the parent never has to search the
    child's own directory."""
    msg = feeds.child_finished_message(
        mode=child.PARALLEL, n=2, label="scan", workflow="general-task", status="ok",
        turns=3, summary="s", collected=("artifacts/from-sub-2/out.csv",))
    assert "Collected into your artifacts/: artifacts/from-sub-2/out.csv" in msg
    assert "the sender's own dir is not in your reach" in msg
    # a child that wrote nothing hands back only its summary — no dangling collection line
    assert "Collected into your artifacts/" not in feeds.child_finished_message(
        mode=child.PARALLEL, n=2, label="scan", workflow="general-task", status="ok",
        turns=3, summary="s")


def test_both_reporters_of_an_exit_name_the_hand_back_one_way():
    """A child's exit reaches the parent through whichever of two reporters wins a race, the
    `wait` observation or the turn-boundary announcement, so the hand-back has one spelling."""
    paths = ("artifacts/from-sub-2/out.csv",)
    waited = format_observation({
        "kind": "wait", "timed_out": False, "still_running": [],
        "finished": [{"n": 2, "label": "scan", "status": "ok", "turns": 3, "mode": "parallel",
                      "summary": "s", "collected": list(paths)}]})
    announced = feeds.child_finished_message(
        mode=child.PARALLEL, n=2, label="scan", workflow="general-task", status="ok",
        turns=3, summary="s", collected=paths)
    line = handback.paths_line(paths)
    assert line in waited and line in announced
