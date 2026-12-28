"""The filesystem actions delete, move and mkdir: held to the write roots and the seals of
`write_file`, a tree needs `recursive`, a move never overwrites, and no removal takes a sealed path
with it."""

from __future__ import annotations

from helpers import action_ctx
from rsched.engine.actions.validate import validate_action
from rsched.engine.files import fsops, read, seals
from rsched.engine.files.fsops import do_delete, do_mkdir, do_move
from slow_folder import unanswering

# ---- validation -----------------------------------------------------------------------------


def test_validation_requires_the_right_fields():
    assert validate_action({"kind": "delete", "say": "x"})
    assert not validate_action({"kind": "delete", "say": "x", "path": "state/old.json"})
    assert validate_action({"kind": "move", "say": "x", "src": "a", "dst": "b",
                            "path": "rogue"})            # stray field rejected
    assert validate_action({"kind": "mkdir", "say": "x"})   # path required
    assert validate_action({"kind": "mkdir", "say": "x", "path": "state/new",
                            "recursive": True})         # recursive is delete's, not mkdir's


def test_validation_refuses_memory_paths_for_all_three():
    for kind, action in (("delete", {"kind": "delete", "path": ".memory/INDEX.md"}),
                         ("move", {"kind": "move", "src": ".memory/note.md",
                                   "dst": "state/note.md"}),
                         ("mkdir", {"kind": "mkdir", "path": ".memory/new"})):
        problems = validate_action(action)
        assert any("may not touch .memory/" in p for p in problems), kind


# ---- handlers: happy paths -----------------------------------------------------------------


def test_mkdir_parents_and_existing(make_routine, tmp_path):
    ctx = action_ctx(make_routine(), tmp_path)
    deep = "state/a/b/c"
    assert do_mkdir({"path": deep, "parents": True}, ctx)["created"] is True
    assert (ctx.routine.dir / deep).is_dir()
    # plain mkdir on the existing path is an error; parents: true treats it as success
    assert "error" in do_mkdir({"path": deep}, ctx)
    assert do_mkdir({"path": deep, "parents": True}, ctx)["created"] is False


def test_move_relocates_and_refuses_overwrite(make_routine, tmp_path):
    ctx = action_ctx(make_routine(), tmp_path)
    src = ctx.routine.dir / "state" / "draft.md"
    src.parent.mkdir(exist_ok=True)
    src.write_text("hello", encoding="utf-8")
    obs = do_move({"src": "state/draft.md", "dst": "state/final/draft.md"}, ctx)
    assert obs["moved"] is True and obs["bytes_moved"] == 5
    assert not src.exists() and (ctx.routine.dir / "state/final/draft.md").read_text(
        encoding="utf-8") == "hello"
    # a second move onto the SAME dst is refused — move never overwrites
    again = ctx.routine.dir / "state" / "draft2.md"
    again.write_text("x", encoding="utf-8")
    err = do_move({"src": "state/draft2.md", "dst": "state/final/draft.md"}, ctx)
    assert "already exists" in err["error"] and again.exists()


def test_delete_file_and_directory_tree(make_routine, tmp_path):
    ctx = action_ctx(make_routine(), tmp_path)
    f = ctx.routine.dir / "state" / "old.json"
    f.parent.mkdir(exist_ok=True)
    f.write_text("x" * 10, encoding="utf-8")
    assert do_delete({"path": "state/old.json"}, ctx)["bytes_freed"] == 10
    assert not f.exists()
    tree = ctx.routine.dir / "state" / "stale"
    tree.mkdir()
    (tree / "a").write_text("y" * 4, encoding="utf-8")
    (tree / "b").write_text("z" * 6, encoding="utf-8")
    # a directory without recursive: true is refused
    assert "recursive: true" in do_delete({"path": "state/stale"}, ctx)["error"]
    gone = do_delete({"path": "state/stale", "recursive": True}, ctx)
    assert gone["type"] == "dir" and gone["bytes_freed"] == 10 and not tree.exists()


def test_a_not_found_refusal_names_the_read_that_would_show_what_is_there(make_routine, tmp_path):
    """"no such path" leaves the run guessing at the name; the parent directory's listing is the
    answer, and read_file returns one."""
    ctx = action_ctx(make_routine(), tmp_path)
    err = do_delete({"path": "state/nope.json"}, ctx)["error"]
    assert "no such path" in err and "read_file its parent directory" in err
    err = do_move({"src": "state/nope.json", "dst": "state/x.json"}, ctx)["error"]
    assert "no such source path" in err and "read_file its parent directory" in err


# ---- the seals ------------------------------------------------------------------------------


def test_runs_and_routine_yaml_are_sealed(make_routine, tmp_path):
    ctx = action_ctx(make_routine(), tmp_path)
    assert "runs/ is engine-owned" in do_delete(
        {"path": "runs/20260716-070000", "recursive": True}, ctx)["error"]
    assert "routine.yaml is config" in do_delete({"path": "routine.yaml"}, ctx)["error"]
    assert "routine.yaml is config" in do_move(
        {"src": "routine.yaml", "dst": "state/config-copy.yaml"}, ctx)["error"]


def test_a_removal_never_takes_a_sealed_path_with_it(make_routine, tmp_path):
    """A removal takes what lies inside the path as well, so neither the routine's own directory
    nor any directory holding a sealed file is removed whole."""
    ctx = action_ctx(make_routine(), tmp_path)
    d = ctx.routine.dir
    for whole in (".", "state/.."):
        err = do_delete({"path": whole, "recursive": True}, ctx)["error"]
        assert "a routine's own directory" in err, whole
    # by its absolute name the entry's PARENT is the routines home, outside every root
    assert "outside the allowed roots" in do_delete({"path": str(d), "recursive": True},
                                                    ctx)["error"]
    assert "a routine's own directory" in do_move(
        {"src": ".", "dst": "state/elsewhere"}, ctx)["error"]
    assert (d / "routine.yaml").is_file() and (d / "runs").is_dir()
    # the operator's finish line goes with no removal of the directory holding it…
    (d / "state" / "finish-line.json").write_text('{"outcomes": []}\n', encoding="utf-8")
    assert "finish line is the operator's" in do_delete(
        {"path": "state", "recursive": True}, ctx)["error"]
    assert "finish line is the operator's" in do_move(
        {"src": "state", "dst": "elsewhere"}, ctx)["error"]
    assert (d / "state" / "finish-line.json").is_file()
    # …and no tree holding a routine's config is removed with it (by name, like every write)
    other = tmp_path / "projects" / "nested-routine"
    other.mkdir(parents=True)
    (other / "routine.yaml").write_text("slug: nested-routine\n", encoding="utf-8")
    ctx.routine.fs_write_roots = [tmp_path / "projects"]
    ctx.seen_paths.add(str(other))
    assert "routine.yaml is config" in do_delete(
        {"path": str(other), "recursive": True}, ctx)["error"]
    assert (other / "routine.yaml").is_file()


def test_delete_and_move_act_on_a_link_not_on_what_it_points_to(make_routine, tmp_path):
    """`rm link` and `mv link x`: following the link would destroy its target and leave the link
    dangling."""
    ctx = action_ctx(make_routine(), tmp_path)
    data = ctx.routine.dir / "state" / "data"
    data.mkdir(parents=True)
    (data / "keep.txt").write_text("precious", encoding="utf-8")
    (ctx.routine.dir / "state" / "alias.txt").symlink_to(data / "keep.txt")
    (ctx.routine.dir / "state" / "shortcut").symlink_to(data)
    gone = do_delete({"path": "state/alias.txt"}, ctx)
    assert gone["type"] == "link"
    assert not (ctx.routine.dir / "state" / "alias.txt").is_symlink()
    assert (data / "keep.txt").read_text(encoding="utf-8") == "precious"
    assert do_move({"src": "state/shortcut", "dst": "state/renamed"}, ctx)["moved"] is True
    assert (ctx.routine.dir / "state" / "renamed").is_symlink() and data.is_dir()
    # a link outside the own dir destroys nothing but itself, so it needs no prior read…
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "dangling").symlink_to(tmp_path / "nowhere")
    ctx.routine.fs_write_roots = [outside]
    assert do_delete({"path": str(outside / "dangling")}, ctx)["removed"] is True


def test_a_stray_paths_field_is_named_as_stray_and_not_as_a_memory_access():
    """Only `read_file` and `view_image` HAVE `paths`. On any other file kind it is a foreign field,
    so the retry names it once, as stray, rather than refusing an access the action never makes."""
    problems = validate_action({"say": "s", "kind": "delete", "paths": [".memory/x"]})
    assert not any(".memory/" in p for p in problems), problems
    assert any("fields ['paths'] do not belong to kind=delete" in p for p in problems), problems
    for kind in ("read_file", "view_image"):
        refused = validate_action({"say": "s", "kind": kind, "paths": ["a", "./.memory/x"]})
        assert any(".memory/" in p for p in refused), (kind, refused)


# ---- folders that do not answer --------------------------------------------------------------


def _slow_tree(ctx, tmp_path):
    root = tmp_path / "nas"
    (root / "old").mkdir(parents=True)
    (root / "old" / "a").write_text("x", encoding="utf-8")
    ctx.routine.fs_write_roots = [root]
    ctx.routine.fs_read_roots = [root]
    ctx.seen_paths.add(str(root / "old"))
    return root / "old"


def test_a_tree_that_cannot_be_searched_is_not_removed(make_routine, tmp_path, monkeypatch):
    """A file no run may remove could lie in it, and the search for one has to end."""
    ctx = action_ctx(make_routine(), tmp_path)
    tree = _slow_tree(ctx, tmp_path)
    monkeypatch.setattr(seals, "HOLDS_S", 0.2)
    with unanswering(monkeypatch, tree) as asked:
        obs = do_delete({"path": str(tree), "recursive": True}, ctx)
    assert "too large or too slow" in obs["error"] and asked
    assert (tree / "a").is_file()


def test_a_size_that_takes_too_long_is_left_out(make_routine, tmp_path, monkeypatch):
    ctx = action_ctx(make_routine(), tmp_path)
    tree = _slow_tree(ctx, tmp_path)
    monkeypatch.setattr(fsops, "SIZE_S", 0.0)
    obs = do_delete({"path": str(tree), "recursive": True}, ctx)
    assert obs["removed"] is True and "bytes_freed" not in obs
    assert not tree.exists()


def test_a_directory_that_does_not_answer_is_an_error_not_a_wait(make_routine, tmp_path,
                                                                 monkeypatch):
    ctx = action_ctx(make_routine(), tmp_path)
    tree = _slow_tree(ctx, tmp_path)
    monkeypatch.setattr(read, "LIST_S", 0.2)
    with unanswering(monkeypatch, tree):
        obs = read.do_read_file({"path": str(tree)}, ctx)
    assert "did not answer" in obs["error"]
