"""A routine's config is replaced whole or not at all: other processes read it while it is saved, and
the one that saves it may die on the way."""

from __future__ import annotations

import os

import pytest

from rsched.core import paths


def test_a_save_that_dies_midway_leaves_the_old_config_and_nothing_else(tmp_path, monkeypatch):
    """A daemon that read half a file would judge the routine broken and stop firing it."""
    path = tmp_path / "routine.yaml"
    paths.atomic_write_yaml(path, {"slug": "r", "enabled": True})
    old, while_writing = path.read_bytes(), []

    def die(_fd: int) -> None:
        while_writing.append(path.read_bytes())
        raise OSError("no space left on device")

    monkeypatch.setattr(os, "fsync", die)
    with pytest.raises(OSError, match="no space"):
        paths.atomic_write_yaml(path, {"slug": "r", "enabled": False})
    assert while_writing == [old] and path.read_bytes() == old
    assert [p.name for p in tmp_path.iterdir()] == ["routine.yaml"]
