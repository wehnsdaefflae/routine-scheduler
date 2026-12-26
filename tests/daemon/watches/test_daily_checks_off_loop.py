"""The daily checks do their work in a thread, once a day, and one that raises ends nothing."""

from __future__ import annotations

import threading

from helpers import tmp_server
from rsched.daemon.watches import migration_deadlines, owed


async def test_the_owed_work_check_runs_off_the_loop(tmp_path, monkeypatch):
    seen: list[bool] = []
    monkeypatch.setattr(owed.OwedWatch, "check", lambda self, today: seen.append(
        threading.current_thread() is threading.main_thread()))
    watch = owed.OwedWatch(tmp_server(tmp_path))
    await watch.tick()
    await watch.tick()                                  # same day: no second pass
    assert seen == [False]


async def test_the_marker_scan_runs_off_the_loop(tmp_path, monkeypatch):
    seen: list[bool] = []

    def scan(_today):
        seen.append(threading.current_thread() is threading.main_thread())
        return []

    monkeypatch.setattr(migration_deadlines, "expired", scan)
    monkeypatch.setattr(migration_deadlines, "due_soon", scan)
    await migration_deadlines.MarkerWatch(tmp_server(tmp_path)).tick()
    assert seen == [False, False]


async def test_an_owed_check_that_raises_kills_nothing(tmp_path, monkeypatch):
    def boom(self, today):
        raise OSError("a routine dir went away")

    monkeypatch.setattr(owed.OwedWatch, "check", boom)
    await owed.OwedWatch(tmp_server(tmp_path)).tick()
