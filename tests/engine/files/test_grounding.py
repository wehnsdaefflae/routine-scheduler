"""A file outside the routine's own directory is not overwritten, moved or deleted by a run that has
not looked at it. A refused read counts as a look, and every message that sends a run to read says
so."""

from __future__ import annotations

import pytest

from helpers import action_ctx
from rsched.engine.files import grounding, read
from rsched.engine.files.fsops import do_delete, do_move
from rsched.engine.files.read import do_read_file
from rsched.engine.files.write import do_write_file
from rsched.engine.loop.run_context import RunContext

# ---- destructive-op grounding --------------------------------------------------------------


def test_unseen_outside_dir_delete_and_move_are_refused(make_routine, tmp_path):
    """The write_file overwrite-gate reasoning, extended to destruction: a path OUTSIDE
    the routine's own dir that this run has never read cannot be deleted or moved away —
    the model must have looked at what it destroys. Reading it once lifts the gate."""
    ctx = action_ctx(make_routine(), tmp_path)
    ext = tmp_path / "conversations" / "c-1"
    ext.mkdir(parents=True)
    ctx.routine.fs_write_roots = [tmp_path / "conversations"]
    target = ext / "LEDGER.md"
    target.write_text("precious", encoding="utf-8")

    err = do_delete({"path": str(target)}, ctx)
    assert "never read" in err["error"] and target.exists()
    err = do_move({"src": str(target), "dst": str(ext / "moved.md")}, ctx)
    assert "never read" in err["error"] and target.exists()

    ctx.seen_paths.add(str(target))                # read it (read_file does this)
    assert do_move({"src": str(target), "dst": str(ext / "moved.md")}, ctx)["moved"] is True
    moved = ext / "moved.md"
    ctx.seen_paths.add(str(moved))                 # the run also read what it now deletes
    assert do_delete({"path": str(moved)}, ctx)["removed"] is True


def test_a_listing_or_a_size_read_grounds_destruction(make_routine, tmp_path):
    """A directory reads as its listing and a binary as its size, and either look satisfies the
    gate, so no run has to read media into memory to be allowed to delete it."""
    ctx = action_ctx(make_routine(), tmp_path)
    videos = tmp_path / "videos"
    pack = videos / "Show S01"
    pack.mkdir(parents=True)
    (pack / "e01.mkv").write_bytes(b"\x1aE\xdf\xa3" + b"\x00" * 64)
    loose = videos / "loose.mkv"
    loose.write_bytes(b"\x00" * 64)
    ctx.routine.fs_write_roots = [videos]

    err = do_delete({"path": str(pack), "recursive": True}, ctx)["error"]
    assert "never read" in err and "a directory reads as its listing" in err
    obs = do_read_file({"path": str(pack)}, ctx)
    assert obs["directory"] is True and "e01.mkv" in obs["content"]
    assert do_delete({"path": str(pack), "recursive": True}, ctx)["removed"] is True
    assert not pack.exists()

    assert "never read" in do_delete({"path": str(loose)}, ctx)["error"]
    refusal = do_read_file({"path": str(loose)}, ctx)
    assert refusal["error"].startswith("binary file (64 bytes)") and refusal["size"] == 64
    assert do_delete({"path": str(loose)}, ctx)["removed"] is True


def _outside(ctx, tmp_path):
    """A writable directory OUTSIDE the routine's own dir — the only place the gate applies."""
    ext = tmp_path / "project"
    ext.mkdir(parents=True, exist_ok=True)
    ctx.routine.fs_write_roots = [ext]
    return ext


@pytest.mark.parametrize("make", [
    pytest.param(lambda p: p.write_bytes(b"\x1aE\xdf\xa3" + b"\x00" * 50), id="binary"),
    pytest.param(lambda p: p.write_text("x" * 2500, encoding="utf-8"), id="oversized"),
])
def test_a_refused_read_says_the_look_was_recorded(make_routine, tmp_path, monkeypatch, make):
    monkeypatch.setattr(read, "READ_MAX_BYTES", 1000)
    ctx = action_ctx(make_routine(), tmp_path)
    blob = ctx.routine.dir / "clip.mkv"
    make(blob)
    obs = read._read_one("clip.mkv", {"max_lines": 1}, ctx)
    assert "error" in obs, obs
    assert "this look is recorded" in obs["error"], obs["error"]
    assert "now allowed" in obs["error"], obs["error"]
    assert str(blob) in ctx.seen_paths          # and the sentence is TRUE


def test_the_destruction_refusal_says_the_refusal_itself_counts(make_routine, tmp_path):
    """The message that sends a run to read_file must not imply the read has to succeed: on a video
    it never can."""
    ctx = action_ctx(make_routine(), tmp_path)
    ext = _outside(ctx, tmp_path)
    target = ext / "season.mkv"
    target.write_bytes(b"\x00" * 64)
    for obs in (do_delete({"path": str(target)}, ctx),
                do_move({"src": str(target), "dst": str(ext / "moved.mkv")}, ctx)):
        assert "the REFUSAL itself counts" in obs["error"], obs
    assert target.exists()


def test_the_overwrite_refusal_says_a_refused_read_counts(make_routine, tmp_path):
    """`write_file`'s own grounding gate sends a run to read_file for the same reason and is
    satisfied by the same refused read, so it owes the same clause."""
    ctx = action_ctx(make_routine(), tmp_path)
    ext = _outside(ctx, tmp_path)
    victim = ext / "clip.mkv"
    victim.write_bytes(b"\x1aE\xdf\xa3" + b"\x00" * 50)
    obs = do_write_file({"path": str(victim), "content": "x"}, ctx)
    assert "OVERWRITES" in obs["error"], obs
    assert "the REFUSAL itself counts" in obs["error"], obs["error"]


def test_the_refused_read_then_really_grounds_the_delete(make_routine, tmp_path, monkeypatch):
    """End to end: the read is refused, the delete that follows is allowed. Without this the
    sentence that says so is a lie."""
    monkeypatch.setattr(read, "READ_MAX_BYTES", 1000)
    ctx = action_ctx(make_routine(), tmp_path)
    ext = _outside(ctx, tmp_path)
    ctx.routine.fs_read_roots = [ext]
    blob = ext / "clip.mkv"
    blob.write_bytes(b"\x1aE\xdf\xa3" + b"\x00" * 50)
    assert "never read" in do_delete({"path": str(blob)}, ctx)["error"]
    refused = read._read_one(str(blob), {"max_lines": 1}, ctx)
    assert "this look is recorded" in refused["error"], refused
    assert do_delete({"path": str(blob)}, ctx)["removed"] is True


def test_the_four_messages_state_one_fact_from_one_place():
    """Four messages in two modules say which looks count, so each carries the one shared clause."""
    assert grounding.WHAT_COUNTS in grounding.OVERWRITE_REFUSAL
    assert grounding.WHAT_COUNTS in grounding.destruction_refusal("deletes")
    assert grounding.REFUSAL_GROUNDS in read._binary_error(10)


def _ctx_with_root(make_routine, tmp_path) -> tuple[RunContext, object]:
    """A run working in its routine dir with `tmp_path/repo` granted as a write root (every
    write root is readable too, read_roots) and `repo/docs` the only `docs/` on disk."""
    ctx = action_ctx(make_routine(), tmp_path)
    repo = tmp_path / "repo"
    (repo / "docs").mkdir(parents=True)
    ctx.routine.fs_write_roots = [repo]
    return ctx, repo


# ---- the gate whose reach this widens -------------------------------------------------------


def test_the_overwrite_gate_still_fires_on_a_file_reached_relatively(make_routine, tmp_path):
    """write_file refuses to replace a file outside the working dir this run has not read.
    That file can now be NAMED relatively, so the refusal has to fire on the resolved path —
    and reading it first grounds the overwrite, exactly as for the absolute form."""
    ctx, repo = _ctx_with_root(make_routine, tmp_path)
    target = repo / "docs" / "designs.md"
    target.write_text("the real designs\n", encoding="utf-8")

    refused = do_write_file({"path": "docs/designs.md", "content": "mine now\n"}, ctx)

    assert refused["error"] == grounding.OVERWRITE_REFUSAL
    assert target.read_text(encoding="utf-8") == "the real designs\n"

    assert do_read_file({"path": "docs/designs.md"}, ctx)["content"] == "the real designs"
    assert "error" not in do_write_file({"path": "docs/designs.md",
                                         "content": "mine now\n"}, ctx)
    assert target.read_text(encoding="utf-8") == "mine now\n"
