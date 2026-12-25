"""The `dir-tree` util (`util-seed/utils/dir-tree`): what one listing holds, in which order, and
what it says about a directory it could not read."""

from __future__ import annotations

import json

import pytest

from seed_utils import load_seed_util


@pytest.fixture
def dir_tree():
    return load_seed_util("dir-tree")


@pytest.fixture
def tree(tmp_path):
    (tmp_path / "a" / "b" / "c").mkdir(parents=True)
    for path in ("z.txt", "a/f.txt", "a/b/g.txt", "a/b/c/h.txt"):
        (tmp_path / path).write_text("hi", encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize(("depth", "paths"), [
    (0, ["z.txt", "a"]),
    (1, ["z.txt", "a", "a/f.txt", "a/b"]),
    (2, ["z.txt", "a", "a/f.txt", "a/b", "a/b/g.txt", "a/b/c"])])
def test_depth_counts_the_directories_opened_below_the_root(dir_tree, tree, depth, paths):
    found = dir_tree.run(str(tree), depth=depth)
    assert [e["path"] for e in found["entries"]] == paths
    assert (found["count"], found["truncated"], found["errors"]) == (len(paths), False, [])


def test_the_cap_cuts_the_listing_and_says_so(dir_tree, tree, capsys):
    assert dir_tree.main([str(tree), "--max", "2", "--json"]) == 0
    found = json.loads(capsys.readouterr().out)
    assert found["truncated"] is True
    assert found["entries"] == [{"path": "z.txt", "type": "file", "size": 2},
                                {"path": "a", "type": "dir", "size": 0}]


def test_an_unreadable_root_is_an_error_and_an_empty_one_is_not(dir_tree, tmp_path, capsys):
    assert dir_tree.main([str(tmp_path / "nope")]) == 1
    said = capsys.readouterr()
    assert said.out == ""
    assert "unreadable, not empty" in said.err
    assert dir_tree.main([str(tmp_path)]) == 0
    assert "entries: 0  truncated: False" in capsys.readouterr().out


def test_a_broken_link_is_listed_without_a_size(dir_tree, tmp_path):
    (tmp_path / "link").symlink_to(tmp_path / "gone")
    assert dir_tree.run(str(tmp_path))["entries"] == [{"path": "link", "type": "file", "size": -1}]


def test_no_root_is_a_usage_error(dir_tree, capsys):
    assert dir_tree.main([]) == 2
    assert "root required" in capsys.readouterr().err
