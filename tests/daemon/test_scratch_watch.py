"""The daemon's look at the scratch folders: which it removes, and which it leaves for a run that
may come back."""

import os
import time
from types import SimpleNamespace

from rsched.core import scratch
from rsched.daemon.watches.scratch import ScratchWatch


def _run(home, slug, ts, *, age=0.0):
    """The scratch folder of one run of the routine `slug` under `home`, `age` seconds old."""
    with scratch.entered(home / slug, ts) as made:
        (made / "left.bin").write_bytes(b"x")
    then = time.time() - age
    os.utime(made, (then, then))
    return made


def _watch(tmp_path, *live):
    """A watch over two homes, whose runner has a run going for each `(home, slug, ts)`."""
    server = SimpleNamespace(routines_home=tmp_path / "routines",
                             conversations_home=tmp_path / "conversations")
    active = {n: SimpleNamespace(run_dir=home / slug / "runs" / ts)
              for n, (home, slug, ts) in enumerate(live)}
    return ScratchWatch(SimpleNamespace(server=server, active=active))


def test_a_folder_nobody_came_back_for_goes_when_its_day_is_over_in_every_home(tmp_path):
    """A failed run can be retried and a parked one answered, so its files wait a day; after
    that a dead run's folder must not hold the disk for ever."""
    routines, talks, old = tmp_path / "routines", tmp_path / "conversations", scratch.KEPT_S + 60
    waiting = _run(routines, "a", "r1")
    dead = _run(routines, "b", "r1", age=old)
    stale_talk = _run(talks, "c-1", "r1", age=old)

    watch = _watch(tmp_path)
    assert sorted(watch.check(frozenset())) == sorted([dead, stale_talk])
    assert waiting.is_dir() and not dead.exists() and not stale_talk.exists()
    assert watch.check(frozenset()) == []


def test_a_live_runs_folder_is_never_touched_however_old(tmp_path):
    working = _run(tmp_path / "routines", "a", "r1", age=scratch.KEPT_S + 60)
    assert _watch(tmp_path).check(frozenset({working})) == []
    assert (working / "left.bin").is_file()


async def test_a_tick_reads_the_live_runs_from_the_runner(tmp_path):
    routines, old = tmp_path / "routines", scratch.KEPT_S + 60
    working = _run(routines, "a", "r1", age=old)
    dead = _run(routines, "b", "r1", age=old)
    await _watch(tmp_path, (routines, "a", "r1")).tick()
    assert working.is_dir() and not dead.exists()
