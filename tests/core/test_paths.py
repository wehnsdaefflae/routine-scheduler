"""`paths` is the cross-process file seam: how a file is replaced, how a stream is appended to
and read back, which lock file a repository has, and where a relative path lands."""

from __future__ import annotations

import os
import signal
import subprocess
import sys

import pytest
import yaml

from rsched.core import paths

#: A writer that dies at the last instant before its rename, by the signal nothing can handle.
KILLED_WRITER = """\
import os, signal, sys
from pathlib import Path
from rsched.core import paths
Path.replace = lambda self, target: os.kill(os.getpid(), signal.SIGKILL)
getattr(paths, sys.argv[1])(sys.argv[2], sys.argv[3])
"""


@pytest.mark.parametrize("writer", ["atomic_write", "atomic_write_json", "atomic_write_yaml"])
def test_a_writer_killed_before_its_rename_leaves_the_old_content_whole(tmp_path, writer):
    target = tmp_path / "state"
    target.write_text("the old content\n", encoding="utf-8")
    died = subprocess.run([sys.executable, "-c", KILLED_WRITER, writer, str(target), "new" * 50],
                          check=False)
    assert died.returncode == -signal.SIGKILL
    assert target.read_text(encoding="utf-8") == "the old content\n"


def test_a_write_that_fails_raises_and_leaves_no_temporary_file(tmp_path, monkeypatch):
    target = tmp_path / "state.json"
    paths.atomic_write_json(target, {"n": 1})

    def full(_fd):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", full)
    with pytest.raises(OSError, match="No space left"):
        paths.atomic_write_json(target, {"n": 2})
    assert paths.read_json(target) == {"n": 1}
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]


def test_atomic_write_sets_the_mode_it_is_given(tmp_path):
    """Without one the file is private: the temporary file's own bits stay."""
    script, plain = tmp_path / "script", tmp_path / "plain"
    paths.atomic_write(script, "x\n", mode=0o750)
    paths.atomic_write(plain, "z\n")
    assert script.stat().st_mode & 0o777 == 0o750
    assert plain.stat().st_mode & 0o777 == 0o600


def test_read_json_answers_its_default_for_a_file_it_cannot_parse(tmp_path):
    """The other half of the asymmetry with `read_yaml`: state the daemon derives again."""
    (tmp_path / "torn.json").write_text('{"a": ', encoding="utf-8")
    assert paths.read_json(tmp_path / "torn.json", {}) == {}
    assert paths.read_json(tmp_path / "missing.json") is None


def test_read_yaml_parses_with_libyaml(tmp_path, monkeypatch):
    """The C parser is part of the contract, not an optimisation to drop quietly."""
    seen: dict[str, object] = {}
    real = yaml.load

    def spy(stream, Loader):  # noqa: N803 — PyYAML's own keyword name
        seen["loader"] = Loader
        return real(stream, Loader=Loader)

    monkeypatch.setattr(yaml, "load", spy)
    source = tmp_path / "routine.yaml"
    source.write_text("slug: uir\nbudgets:\n  max_turns: 12\n", encoding="utf-8")

    assert paths.read_yaml(source) == {"slug": "uir", "budgets": {"max_turns": 12}}
    assert seen["loader"] is yaml.CSafeLoader


def test_read_yaml_reads_an_empty_document_as_the_default(tmp_path):
    (tmp_path / "empty.yaml").write_text("", encoding="utf-8")
    assert paths.read_yaml(tmp_path / "empty.yaml", {}) == {}


def test_read_yaml_lets_a_broken_file_raise(tmp_path):
    """The asymmetry with read_json: a default handed back for an unparseable file would
    rewrite the operator's hand-broken config FROM that default."""
    (tmp_path / "broken.yaml").write_text("a: [1, 2\nb: }\n", encoding="utf-8")
    with pytest.raises(yaml.YAMLError):
        paths.read_yaml(tmp_path / "broken.yaml", {})


def test_append_jsonl_round_trips_through_jsonl_records(tmp_path):
    """The stream pair: one writer, one reader. A value holding U+2028 stays on its line —
    `str.splitlines` would cut it there, so the reader splits on the newline byte alone."""
    path = tmp_path / "deep" / "stream.jsonl"
    rows = [{"n": 1, "text": "a b\u0085c"}, {"n": 2, "text": "plain"}]
    paths.append_jsonl(path, *rows)
    paths.append_jsonl(path)                          # nothing to append writes nothing
    assert paths.read_jsonl(path) == rows
    assert path.read_text(encoding="utf-8").count("\n") == 2


def test_jsonl_records_keeps_every_good_row_around_a_bad_one(tmp_path):
    """Hand-trimmed, restored or torn by a writer that died mid-line: one bad row never hides
    the rest, and a missing file reads as empty."""
    path = tmp_path / "s.jsonl"
    path.write_bytes(b'{"a": 1}\n\n[1, 2]\n"text"\nnot json\n{"b": 2}\n{"c": "\xe2\x80')
    assert paths.read_jsonl(path) == [{"a": 1}, {"b": 2}]
    assert paths.read_jsonl(tmp_path / "missing.jsonl") == []


def test_append_jsonl_hands_the_kernel_one_write(tmp_path, monkeypatch):
    """Several processes append to the same streams; a line reaches the file in ONE write(2),
    the unit an O_APPEND file takes whole, never in buffer-sized pieces another line can land
    between."""
    writes: list[int] = []
    real = os.write

    def spy(fd, data):
        writes.append(len(data))
        return real(fd, data)

    monkeypatch.setattr(os, "write", spy)
    paths.append_jsonl(tmp_path / "s.jsonl", {"big": "x" * 70_000}, {"next": 1})
    assert len(writes) == 1


# ---- resolve_rel: where a RELATIVE path lands ------------------------------------------------
#
# The action schema promises "relative to your working directory (or an allowed root)".
# `prefer_existing` keeps that promise in three passes, `base` first in each: the first root
# holding the path, then the first root holding its PARENT (so a creating write is symmetric),
# else `base / rel`. The action layer passes it; every other caller joins to `base` alone.


def _two_roots(tmp_path):
    base, root = tmp_path / "base", tmp_path / "root"
    (base / "state").mkdir(parents=True)
    (root / "docs").mkdir(parents=True)
    return base, root


def test_resolve_rel_finds_a_relative_path_in_an_extra_root(tmp_path):
    base, root = _two_roots(tmp_path)
    (root / "docs" / "designs.md").write_text("x", encoding="utf-8")
    got = paths.resolve_rel(base, "docs/designs.md", [root], prefer_existing=True)
    assert got == (root / "docs" / "designs.md").resolve()


def test_resolve_rel_prefers_base_over_an_extra_root(tmp_path):
    """The same relative path in both: `base` wins."""
    base, root = _two_roots(tmp_path)
    (base / "docs").mkdir()
    for d in (base, root):
        (d / "docs" / "designs.md").write_text("x", encoding="utf-8")
    got = paths.resolve_rel(base, "docs/designs.md", [root], prefer_existing=True)
    assert got == (base / "docs" / "designs.md").resolve()


def test_resolve_rel_places_a_new_file_where_its_directory_already_is(tmp_path):
    """Creation: the file exists nowhere, so the PARENT decides — `docs/` is only in the extra
    root, so that is where a new sibling belongs."""
    base, root = _two_roots(tmp_path)
    got = paths.resolve_rel(base, "docs/new.md", [root], prefer_existing=True)
    assert got == (root / "docs" / "new.md").resolve()


def test_resolve_rel_prefers_bases_own_directory_for_a_new_file(tmp_path):
    base, root = _two_roots(tmp_path)
    (base / "docs").mkdir()
    got = paths.resolve_rel(base, "docs/new.md", [root], prefer_existing=True)
    assert got == (base / "docs" / "new.md").resolve()


def test_resolve_rel_falls_back_to_the_base_join(tmp_path):
    """Pass 3 — neither the path nor its parent exists anywhere: the plain join."""
    base, root = _two_roots(tmp_path)
    got = paths.resolve_rel(base, "newdir/f.txt", [root], prefer_existing=True)
    assert got == (base / "newdir" / "f.txt").resolve()


def test_resolve_rel_still_refuses_a_path_outside_every_root(tmp_path):
    base, root = _two_roots(tmp_path)
    (tmp_path / "elsewhere").mkdir()
    with pytest.raises(PermissionError, match="outside the allowed roots"):
        paths.resolve_rel(base, "../elsewhere/x.md", [root], prefer_existing=True)


def test_resolve_rel_never_falls_back_to_an_ancestor_of_base(tmp_path):
    """A root CONTAINING `base` is an ancestor, not an alternative — `base` is the more
    specific place for that name.
    """
    routine = tmp_path / "routines" / "edu"
    (routine / "state").mkdir(parents=True)
    workspace = routine / "jobs" / "alpha"
    workspace.mkdir(parents=True)
    got = paths.resolve_rel(workspace, "state/progress.md", [routine], prefer_existing=True)
    assert got == (workspace / "state" / "progress.md").resolve()


def test_resolve_rel_leaves_every_other_caller_on_the_base_join(tmp_path):
    """Default off: the web file APIs, pending edits, boot and authoring resolve a relative
    path under `base` alone, whatever an extra root happens to hold."""
    base, root = _two_roots(tmp_path)
    (root / "docs" / "designs.md").write_text("x", encoding="utf-8")
    assert paths.resolve_rel(base, "docs/designs.md", [root]) == \
        (base / "docs" / "designs.md").resolve()


def test_resolve_rel_only_checks_an_absolute_path_against_the_roots(tmp_path):
    """An absolute path names one place under either setting: it is allowed there or refused."""
    base, root = _two_roots(tmp_path)
    inside = root / "docs" / "designs.md"
    inside.write_text("x", encoding="utf-8")
    outside = tmp_path / "elsewhere" / "x.md"
    for kw in ({}, {"prefer_existing": True}):
        assert paths.resolve_rel(base, str(inside), [root], **kw) == inside.resolve()
        with pytest.raises(PermissionError):
            paths.resolve_rel(base, str(outside), [root], **kw)


# ---- the locks -------------------------------------------------------------------------------


def test_repo_lock_path_targets_the_git_dir(tmp_path):
    (tmp_path / ".git").mkdir()
    sub = tmp_path / "utils" / "x"
    sub.mkdir(parents=True)
    want = tmp_path.resolve() / ".git" / "rsched-commit.lock"
    assert paths.repo_lock_path(sub) == want            # any subdir agrees on one lock
    assert paths.repo_lock_path(tmp_path) == want


def test_file_lock_is_exclusive_then_reacquirable(tmp_path):
    lock = tmp_path / "x.lock"
    with paths.file_lock(lock) as first:
        assert first is True
        with paths.file_lock(lock, timeout=0.1) as second:
            assert second is False                # held: the caller decides what it may still do
    with paths.file_lock(lock, timeout=0.1) as third:   # released on exit
        assert third is True
