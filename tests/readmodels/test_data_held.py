"""What a routine holds on disk: its own directory and its runs' scratch folders, each file once,
and a reading that did not end in time is no reading."""

from __future__ import annotations

import os
from pathlib import Path

import fake_disk
from rsched.core import scratch
from rsched.readmodels import data_held

KB = 1024


def _routine(home: Path, slug: str = "alpha") -> Path:
    made = home / slug
    (made / "runs" / "20260101-000000").mkdir(parents=True)
    (made / "routine.yaml").write_text("name: x\n", encoding="utf-8")
    return made


def _fill(path: Path, kb: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(os.urandom(kb * KB))
    return path


def test_a_routine_holds_its_directory_and_the_scratch_of_its_runs(tmp_path):
    """The scratch folder lies beside the routine, not in it, and is still the routine's; another
    routine's is not."""
    mine, other = _routine(tmp_path), _routine(tmp_path, "beta")
    _fill(mine / "work" / "tree.bin", 400)
    _fill(scratch.folder(mine, "20260101-000000") / "dl.bin", 300)
    _fill(scratch.folder(other, "20260101-000000") / "dl.bin", 900)
    held = data_held.held(mine)
    assert held is not None
    parts = dict(held.parts)
    assert 400 * KB <= parts["work"] < 450 * KB
    assert 300 * KB <= parts[data_held.SCRATCH_PART] < 350 * KB
    assert held.total == sum(parts.values()) < 800 * KB
    assert [name for name, _ in held.parts[:2]] == ["work", data_held.SCRATCH_PART]


def test_a_file_with_two_names_counts_once_and_a_link_is_not_followed(tmp_path):
    """A hard link adds nothing, and a symlink adds only itself: what it points at belongs to
    whoever holds it."""
    mine = _routine(tmp_path)
    outside = _fill(tmp_path / "elsewhere" / "big.bin", 800)
    _fill(mine / "a.bin", 200)
    before = data_held.held(mine)
    os.link(mine / "a.bin", mine / "again.bin")
    (mine / "pointer").symlink_to(outside.parent, target_is_directory=True)
    (mine / "runs" / "pointer").symlink_to(outside.parent, target_is_directory=True)
    after = data_held.held(mine)
    assert before is not None and after is not None
    assert after.total - before.total < 20 * KB


def test_a_sparse_file_counts_what_it_occupies(tmp_path):
    mine = _routine(tmp_path)
    with (mine / "sparse.bin").open("wb") as fh:
        fh.truncate(500 * 1024 * KB)
    held = data_held.held(mine)
    assert held is not None
    assert held.total < 100 * KB


def test_a_walk_that_runs_out_of_time_is_no_reading(tmp_path, monkeypatch):
    """Never a partial sum: a routine half measured would read as lighter than it is."""
    mine = _routine(tmp_path)
    _fill(mine / "work" / "deep" / "f.bin", 10)
    monkeypatch.setattr(data_held.bounded, "within_seconds",
                        lambda _seconds, work: work(lambda: True))
    assert data_held.held(mine) is None


def test_the_bar_is_the_fixed_figure_or_the_disks_share_where_that_is_less(tmp_path, monkeypatch):
    fake_disk.install(monkeypatch, free=1, total=1000 * fake_disk.GB)
    assert data_held.bar(tmp_path) == data_held.BAR_BYTES
    fake_disk.install(monkeypatch, free=1, total=40 * fake_disk.GB)
    assert data_held.bar(tmp_path) == 2 * fake_disk.GB


def test_a_disk_that_cannot_be_measured_has_no_bar(tmp_path, monkeypatch):
    def gone(_path):
        raise OSError("stale handle")

    monkeypatch.setattr(data_held.shutil, "disk_usage", gone)
    assert data_held.bar(tmp_path) is None


def test_only_a_routines_own_directory_is_a_holder(tmp_path):
    """The scratch home, the control folder and a stray directory hold no routine."""
    _routine(tmp_path)
    (tmp_path / ".scratch" / "abc").mkdir(parents=True)
    (tmp_path / "stray").mkdir()
    assert [p.name for p in data_held.holders(tmp_path)] == ["alpha"]
    assert data_held.holders(tmp_path / "missing") == []


def test_the_reading_says_what_is_held_against_the_bar_and_names_the_largest():
    held = data_held.Held(13 * fake_disk.GB, (("work", 12 * fake_disk.GB), (".git", fake_disk.GB)))
    said = held.said(10 * fake_disk.GB)
    assert said.startswith("holds 13.0 GB, its bar is 10.0 GB")
    assert "work 12.0 GB" in said
