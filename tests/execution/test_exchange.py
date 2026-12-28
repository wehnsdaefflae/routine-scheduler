"""The folder the engine and one command hand files over in: fresh for each call, gone afterwards,
and no way for a command to turn the engine's own cleaning or reading on another folder."""

from __future__ import annotations

import os

import pytest

from rsched.engine.files import docread
from rsched.execution import exchange

OLD = 1_700_000_000


def test_it_is_fresh_ignored_by_git_and_gone_afterwards(tmp_path):
    with exchange.folder(tmp_path, "spend") as one, exchange.folder(tmp_path, "spend") as two:
        assert one != two and one.is_dir()
        assert one.parent == tmp_path / exchange.EXCHANGE_DIR
    assert list((tmp_path / exchange.EXCHANGE_DIR).iterdir()) == []
    assert f"{exchange.EXCHANGE_DIR}/" in (tmp_path / ".gitignore").read_text().splitlines()


def test_what_a_killed_engine_left_is_removed_and_a_running_calls_folder_is_not(tmp_path):
    left = tmp_path / exchange.EXCHANGE_DIR / "document-old"
    left.mkdir(parents=True)
    os.utime(left, (OLD, OLD))
    with exchange.folder(tmp_path, "spend") as running, exchange.folder(tmp_path, "pins"):
        assert running.is_dir() and not left.exists()


def test_a_link_put_in_its_place_leads_the_cleaning_nowhere(tmp_path):
    """A child run's commands may replace it, and the engine cleans with the operator's rights."""
    home, routine = tmp_path / "home", tmp_path / "routine"
    kept = home / "kept"
    kept.mkdir(parents=True)
    os.utime(kept, (OLD, OLD))
    routine.mkdir()
    (routine / exchange.EXCHANGE_DIR).symlink_to(home)
    with exchange.folder(routine, "spend") as made:
        assert made.resolve().is_relative_to(routine)
    assert kept.is_dir()


def test_a_converted_text_that_is_a_link_is_not_copied_into_the_cache(tmp_path):
    secret, part, text = tmp_path / "secret", tmp_path / "part.md", tmp_path / "cache" / "text.md"
    secret.write_text("s")
    part.symlink_to(secret)
    text.parent.mkdir()
    with pytest.raises(OSError, match="symbolic links"):
        docread._store(part, text)
    assert list(text.parent.iterdir()) == []
