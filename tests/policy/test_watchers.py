"""What every watcher of the daemon owes, read from the source so that one added later is covered:
its work leaves the event loop, and what it files is an event the console shows.
"""

from __future__ import annotations

import inspect
import re

import pytest

import rsched.daemon.upkeep as upkeep_mod
from rsched.health import vocab
from tree_index import SRC


def _off_tick_watchers() -> dict[str, type]:
    """Every watcher `Upkeep` starts through `_off_tick`: its attribute and its class."""
    source = (SRC / "daemon" / "upkeep.py").read_text(encoding="utf-8")
    started = re.findall(r'_off_tick\("[^"]+", self\.(\w+)\.tick\)', source)
    built = dict(re.findall(r"self\.(\w+) = (\w+)\(", source))
    return {attr: getattr(upkeep_mod, built[attr]) for attr in started if attr in built}


def test_every_off_tick_watcher_hands_its_work_to_a_thread():
    """`_off_tick` starts a watcher as a task ON the loop, so one that calls blocking work directly
    holds every request and fire behind it. The word in the class is no proof that nothing
    blocks; its absence is proof that something does."""
    watchers = _off_tick_watchers()
    assert "markers" in watchers and len(watchers) >= 6, watchers
    on_the_loop = [attr for attr, cls in watchers.items()
                   if "asyncio.to_thread" not in inspect.getsource(cls)]
    assert not on_the_loop


@pytest.mark.parametrize("event", ["migration_due_soon", "migration_expired", "backup_stale",
                                   "postdeploy_failed", "data_heavy"])
def test_what_a_watcher_files_is_shown_as_blocked_work(event):
    """The console folds only `BLOCKED_EVENTS`, each under its label, and counts the rows, so a
    cooldown on one would make the fleet look less stuck than it is."""
    assert event in vocab.EVENTS
    assert vocab.BLOCKED_EVENTS[event].strip()
    assert event not in vocab.REPEAT_COOLDOWN_HOURS


def test_the_util_stats_snapshot_has_one_writer():
    """A pass costs seconds, so a run that wrote it at its end too would pay for a file no run
    reads."""
    writers = {path.relative_to(SRC).as_posix() for path in SRC.rglob("*.py")
               if "write_util_stats_snapshot" in path.read_text(encoding="utf-8")}
    assert writers == {"daemon/watches/util_stats_snapshot.py", "readmodels/stats/util_calls.py"}
