"""Where a relative action path lands: the working directory's own copy first, then the granted
root that holds it, and for a new file the root that holds its parent."""

from __future__ import annotations

from helpers import action_ctx
from rsched.engine.files.fsops import do_mkdir
from rsched.engine.files.read import do_read_file
from rsched.engine.files.write import do_write_file
from rsched.engine.loop.run_context import RunContext


def _ctx_with_root(make_routine, tmp_path) -> tuple[RunContext, object]:
    """A run working in its routine dir with `tmp_path/repo` granted as a write root (every
    write root is readable too, read_roots) and `repo/docs` the only `docs/` on disk."""
    ctx = action_ctx(make_routine(), tmp_path)
    repo = tmp_path / "repo"
    (repo / "docs").mkdir(parents=True)
    ctx.routine.fs_write_roots = [repo]
    return ctx, repo


# ---- the read side: the defect as it was reported -------------------------------------------


def test_read_file_reaches_a_granted_root_by_a_relative_path(make_routine, tmp_path):
    ctx, repo = _ctx_with_root(make_routine, tmp_path)
    (repo / "docs" / "designs.md").write_text("the designs\n", encoding="utf-8")

    obs = do_read_file({"kind": "read_file", "path": "docs/designs.md"}, ctx)

    assert "error" not in obs, obs.get("error")
    assert obs["content"] == "the designs"


def test_the_working_directory_wins_over_a_granted_root(make_routine, tmp_path):
    """The same relative path exists in both, and the working directory's copy is the one read."""
    ctx, repo = _ctx_with_root(make_routine, tmp_path)
    (repo / "docs" / "designs.md").write_text("the repo copy\n", encoding="utf-8")
    (ctx.routine.dir / "docs").mkdir()
    (ctx.routine.dir / "docs" / "designs.md").write_text("my own copy\n", encoding="utf-8")

    assert do_read_file({"path": "docs/designs.md"}, ctx)["content"] == "my own copy"


# ---- the write side: creation is symmetric --------------------------------------------------


def test_a_creating_write_lands_in_the_root_that_holds_the_directory(make_routine, tmp_path):
    """A brand-new file exists nowhere, so the PARENT decides: `docs/` is in the granted root
    and nowhere else, so that is where the new file's siblings are."""
    ctx, repo = _ctx_with_root(make_routine, tmp_path)

    obs = do_write_file({"kind": "write_file", "path": "docs/new.md", "content": "fresh\n"}, ctx)

    assert "error" not in obs, obs.get("error")
    assert (repo / "docs" / "new.md").read_text(encoding="utf-8") == "fresh\n"
    assert not (ctx.routine.dir / "docs").exists()


def test_a_creating_write_prefers_the_working_directorys_own_directory(make_routine, tmp_path):
    """When the working directory holds that directory too it wins, which is every `state/x` and
    `artifacts/y` a run writes."""
    ctx, repo = _ctx_with_root(make_routine, tmp_path)
    (ctx.routine.dir / "docs").mkdir()

    do_write_file({"path": "docs/new.md", "content": "fresh\n"}, ctx)

    assert (ctx.routine.dir / "docs" / "new.md").read_text(encoding="utf-8") == "fresh\n"
    assert not (repo / "docs" / "new.md").exists()


def test_a_write_whose_parent_exists_nowhere_still_lands_under_the_working_dir(make_routine,
                                                                              tmp_path):
    """`newdir/f.txt` creates the directory under the working directory, never in a granted root."""
    ctx, repo = _ctx_with_root(make_routine, tmp_path)

    do_write_file({"path": "newdir/f.txt", "content": "x"}, ctx)

    assert (ctx.routine.dir / "newdir" / "f.txt").is_file()
    assert not (repo / "newdir").exists()


def test_mkdir_parents_is_unchanged_when_the_parent_exists_nowhere(make_routine, tmp_path):
    """`mkdir parents: true` legitimately names a path whose parent exists nowhere — the
    parent test must not divert it into a granted root."""
    ctx, repo = _ctx_with_root(make_routine, tmp_path)

    obs = do_mkdir({"kind": "mkdir", "path": "newtree/sub", "parents": True}, ctx)

    assert obs["created"] is True
    assert (ctx.routine.dir / "newtree" / "sub").is_dir()
    assert not (repo / "newtree").exists()
