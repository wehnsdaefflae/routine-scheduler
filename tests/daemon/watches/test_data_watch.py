"""The data watch: a routine or conversation over its bar is named once a day, one under it never,
and what could not be measured is unknown to the console."""

from __future__ import annotations

import os
import threading
from pathlib import Path

import fake_disk
from helpers import server_config
from rsched.core.paths import read_jsonl
from rsched.daemon.watches import data_held as watch_mod
from rsched.daemon.watches.data_held import DataWatch
from rsched.health.stream import HEALTH_EVENTS_FILE
from rsched.readmodels import data_held

MB = 1024 ** 2


def _server(tmp_path: Path):
    server = server_config(routines_home=tmp_path / "routines",
                           conversations_home=tmp_path / "conversations")
    for home in (server.routines_home, server.conversations_home):
        home.mkdir(parents=True)
    return server


def _holder(home: Path, slug: str, kb: int) -> Path:
    made = home / slug
    made.mkdir()
    (made / "routine.yaml").write_text("name: x\n", encoding="utf-8")
    (made / "data.bin").write_bytes(os.urandom(kb * 1024))
    return made


def _rows(server) -> list[dict]:
    return [r for r in read_jsonl(server.routines_home / ".control" / HEALTH_EVENTS_FILE)
            if r["event"] == "data_heavy"]


def _small_disk(monkeypatch) -> None:
    """A disk whose bar is one megabyte."""
    fake_disk.install(monkeypatch, free=1, total=20 * MB)


def test_what_holds_more_than_its_bar_is_named_and_what_holds_less_is_not(tmp_path, monkeypatch):
    """A conversation counts as a routine does, and the row says how much and where."""
    server = _server(tmp_path)
    _small_disk(monkeypatch)
    _holder(server.routines_home, "hoarder", 3000)
    _holder(server.routines_home, "tidy", 10)
    _holder(server.conversations_home, "c-20260101-000000", 2000)
    watch = DataWatch(server)
    assert watch.check() == {"hoarder": True, "tidy": False, "c-20260101-000000": True}
    rows = {r["routine"]: r for r in _rows(server)}
    assert set(rows) == {"hoarder", "c-20260101-000000"}
    assert rows["hoarder"]["bar"] == MB
    assert rows["hoarder"]["bytes"] >= 3000 * 1024
    assert "data.bin" in rows["hoarder"]["detail"]


def test_one_row_speaks_for_a_routine_for_a_day(tmp_path, monkeypatch):
    server = _server(tmp_path)
    _small_disk(monkeypatch)
    _holder(server.routines_home, "hoarder", 3000)
    watch = DataWatch(server)
    watch.check()
    watch.check()
    assert len(_rows(server)) == 1


def test_the_console_reads_the_last_check_and_nothing_older(tmp_path, monkeypatch):
    """Over, under, and gone since (holds nothing); before any check, and once the reading is
    too old, the answer is unknown."""
    server = _server(tmp_path)
    _small_disk(monkeypatch)
    _holder(server.routines_home, "hoarder", 3000)
    _holder(server.routines_home, "tidy", 10)
    watch = DataWatch(server)
    assert watch.current("hoarder") is None
    watch.check()
    assert watch.current("hoarder") is True
    assert watch.current("tidy") is False
    assert watch.current("deleted-since") is False
    clock = watch_mod.monotonic()
    monkeypatch.setattr(watch_mod, "monotonic", lambda: clock + watch_mod.READING_MAX_AGE_S + 1)
    assert watch.current("hoarder") is None


def test_a_routine_that_could_not_be_measured_is_unknown_and_files_nothing(tmp_path, monkeypatch):
    """And the home that stopped answering is not walked again for the routines after it."""
    server = _server(tmp_path)
    _small_disk(monkeypatch)
    _holder(server.routines_home, "a-first", 3000)
    _holder(server.routines_home, "b-second", 3000)
    asked: list[str] = []

    def never(routine_dir: Path):
        asked.append(routine_dir.name)

    monkeypatch.setattr(data_held, "held", never)
    watch = DataWatch(server)
    assert watch.check() == {"a-first": None, "b-second": None}
    assert asked == ["a-first"]
    assert watch.current("a-first") is None
    assert _rows(server) == []


def test_a_disk_with_no_bar_measures_nothing(tmp_path, monkeypatch):
    server = _server(tmp_path)
    _holder(server.routines_home, "hoarder", 3000)
    monkeypatch.setattr(data_held, "bar", lambda _home: None)
    assert DataWatch(server).check() == {"hoarder": None}
    assert _rows(server) == []


async def test_the_check_runs_off_the_loop_and_one_that_raises_kills_nothing(tmp_path,
                                                                              monkeypatch):
    """And the reading it would have replaced is dropped: an old one must not pass for current."""
    seen: list[bool] = []

    def check(self):
        seen.append(threading.current_thread() is threading.main_thread())
        raise OSError("a home went away")

    monkeypatch.setattr(DataWatch, "check", check)
    watch = DataWatch(_server(tmp_path))
    watch._kept = ({"hoarder": True}, watch_mod.monotonic())
    await watch.tick()
    await watch.tick()                                  # inside the interval: no second pass
    assert seen == [False]
    assert watch.current("hoarder") is None
