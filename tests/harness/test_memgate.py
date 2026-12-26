"""A test session is charged for what it will really start, runs no more workers than fit, and
waits for room before it collects anything (tests/support/memgate.py, and the worker counts of
tests/support/browsersource.py). What happens past the charge is test_memgate_watchdog.py's."""

from __future__ import annotations

import itertools
import types

import pytest

import browsersource
import memgate
import session_hooks

#: The ceilings the charges have to fit inside, in MB: the engine container's cgroup, and the
#: `uitest` container's (docker-compose.override.yml).
ENGINE_CGROUP_MB = 5 * 1024
UITEST_CGROUP_MB = 4096

#: What the engine cgroup holds with a test controller and nothing else, at its worst, and what
#: one live routine run holds beside it, at its lightest.
IDLE_HOLD_MB = 1200
LIVE_RUN_MB = 1086


def _config(dist: str = "worksteal", numprocesses: int = 4, markexpr: str = "not ui", **more):
    return types.SimpleNamespace(option=types.SimpleNamespace(
        dist=dist, numprocesses=numprocesses, markexpr=markexpr, loadgroup=False), **more)


# ---- the charge ---------------------------------------------------------------------------

@pytest.mark.parametrize(("charge", "measured_hold", "ceiling"), [
    pytest.param(memgate.NEED_MB["serial"], 2700, ENGINE_CGROUP_MB, id="serial"),
    pytest.param(memgate.fast_need_mb(3), 2970, ENGINE_CGROUP_MB, id="fast-3-workers"),
    pytest.param(memgate.CONTROLLER_HOLD_MB + 3 * memgate.PER_WORKER_HOLD_MB, 2970,
                 ENGINE_CGROUP_MB, id="fast-3-workers-unrounded"),
    pytest.param(memgate.NEED_MB["fast"], 3367, ENGINE_CGROUP_MB, id="fast-4-workers"),
    pytest.param(memgate.fast_need_mb(browsersource.FAST_WORKERS), 3367, ENGINE_CGROUP_MB,
                 id="fast-ceiling"),
    pytest.param(memgate.NEED_MB["browser"], 2440, UITEST_CGROUP_MB, id="browser"),
])
def test_a_charge_covers_the_measured_hold_and_fits_its_container(charge, measured_hold, ceiling):
    """Below the hold a stage was measured at, the wait reports safety it never checked; at the
    ceiling or above, it can never be satisfied and every session waits out its deadline."""
    assert measured_hold <= charge < ceiling


def test_the_browser_charge_stays_close_to_the_measured_peak():
    """A charge padded towards the container's ceiling refuses a stage that has ample room."""
    assert memgate.NEED_MB["browser"] - 2440 <= 256
    assert memgate.NEED_MB["browser"] >= browsersource.BROWSER_WORKERS * 250


def test_the_fast_charge_rises_with_the_workers_and_never_falls_below_serial():
    """A fast run IS a serial run plus workers. It is rounded up on the MB figure, never on the
    GB one, which would round below the hold it has to cover."""
    charges = [memgate.fast_need_mb(n) for n in range(browsersource.FAST_WORKERS + 1)]
    assert charges == sorted(charges) and all(mb % 256 == 0 for mb in charges), charges
    assert charges[0] >= memgate.need_mb("serial")
    assert memgate.NEED_MB["fast"] >= browsersource.FAST_WORKERS * 600
    assert memgate.NEED_MB["serial"] < memgate.NEED_MB["fast"]
    assert memgate.NEED_MB["fast"] == memgate.fast_need_mb(browsersource.FAST_WORKERS)


@pytest.mark.parametrize(("dist", "numprocesses", "markexpr", "selection"), [
    ("no", 0, "not ui", "serial"),
    ("worksteal", 4, "not ui", "fast"),
    ("no", 0, "", "browser"),          # markers decide the browser price, whatever the workers
    ("worksteal", 4, "ui", "browser"),
])
def test_a_session_is_priced_by_what_it_will_start(dist, numprocesses, markexpr, selection):
    """A two-file `-n 0` call charged the four-worker price is refused on a box that fits it."""
    assert memgate.selection_for(_config(dist, numprocesses), markexpr) == selection


# ---- how many workers fit -----------------------------------------------------------------

@pytest.mark.parametrize(("cores", "headroom", "workers"), [
    (11, ENGINE_CGROUP_MB - IDLE_HOLD_MB, browsersource.FAST_WORKERS),   # an idle box pays nothing
    (11, ENGINE_CGROUP_MB - IDLE_HOLD_MB - LIVE_RUN_MB, 2),   # beside a live run: smaller, not refused
    (11, 0, 2),
    (11, 10 ** 6, browsersource.FAST_WORKERS),
    (1, 10 ** 6, 2),
    (3, 10 ** 6, 3),
    (11, None, browsersource.FAST_WORKERS),      # no cgroup ceiling to read: nothing changes
])
def test_the_worker_count_is_the_largest_that_fits(cores, headroom, workers):
    """Between the floor of two and the ceiling, the count and the charge come from one figure,
    so a session never waits for memory its own worker count could not leave free."""
    assert browsersource.fast_workers(cores, headroom=lambda: headroom) == workers
    if headroom and workers > browsersource.MIN_FAST_WORKERS:
        assert memgate.fast_need_mb(workers) <= headroom
    if workers == browsersource.MIN_FAST_WORKERS and headroom and cores > workers:
        assert memgate.fast_need_mb(workers) <= headroom < memgate.fast_need_mb(workers + 1)


@pytest.mark.parametrize(("host", "cgroup", "headroom"), [
    (4000, 1500, 1500), (1200, 4000, 1200), (None, 2000, 2000), (2000, None, 2000),
    (None, None, None),
])
def test_the_headroom_is_the_smaller_reading_there_is(host, cgroup, headroom):
    """The wait enforces both readings, so the count is cut against both as well."""
    assert memgate.headroom_mb(read=lambda: host, read_cgroup=lambda: cgroup) == headroom


def test_dash_n_auto_follows_the_live_headroom_for_the_fast_suite_alone(monkeypatch):
    """The browser selection is priced by its Chromiums in another container's cgroup, so this
    one's headroom cannot cut its worker count."""
    monkeypatch.setattr(memgate, "cgroup_headroom_mb",
                        lambda *_a: ENGINE_CGROUP_MB - IDLE_HOLD_MB - LIVE_RUN_MB)
    monkeypatch.setattr(memgate, "available_mb", lambda *_a: 10 ** 6)
    assert browsersource.auto_workers(12, "not ui") == 2
    assert browsersource.auto_workers(12, "") == browsersource.BROWSER_WORKERS == 4


# ---- the wait -----------------------------------------------------------------------------

@pytest.fixture
def wait(monkeypatch):
    """`wait_for_memory` over scripted readings (the last one repeats) on a clock only its own
    sleeps move. Returns (what it admitted, the seconds it waited)."""
    monkeypatch.delenv("RSCHED_TEST_MEM_WAIT", raising=False)
    monkeypatch.setenv("RSCHED_TEST_MEM_WAIT_S", "30")

    def _wait(selection, workers=0, *, host, cgroup, hold=0):
        slept: list[float] = []

        def reader(values):
            last = itertools.chain(values, itertools.repeat(values[-1]))
            return lambda: next(last)

        admitted = memgate.wait_for_memory(
            selection, workers, read=reader(host), read_cgroup=reader(cgroup),
            read_hold=lambda: hold, sleep=slept.append, clock=lambda: sum(slept))
        return admitted, sum(slept)

    return _wait


@pytest.mark.parametrize(("selection", "host", "cgroup", "seconds"), [
    ("serial", [9000], [None], 0),
    ("fast", [9000], [None], 0),
    ("serial", [1000, 1200, 4000], [None], 30),
    ("fast", [9000], [1000, 4000], 15),       # the host's headroom says nothing of the cgroup's
    ("browser", [2290], [4040], 0),           # bound by its own container, never by the host
])
def test_a_session_starts_at_its_charge_once_every_reading_covers_it(wait, selection, host,
                                                                     cgroup, seconds):
    """What it is admitted at is the CHARGE, never the memory that happened to be free."""
    assert wait(selection, host=host, cgroup=cgroup) == (memgate.NEED_MB[selection], seconds)


@pytest.mark.parametrize(("selection", "workers", "host", "cgroup", "hold", "bound", "said"), [
    ("fast", 0, 500, None, 1264, 1764, ["host memory still has only 500 MB", "3840 MB"]),
    ("fast", 3, 9000, 500, 0, 500, ["this container's cgroup still has only 500 MB",
                                    "at 3 xdist workers", "wants 3072 MB"]),
    ("serial", 0, 9000, 500, 0, 500, ["no xdist workers", "2816 MB"]),
    ("browser", 0, 8000, 500, 100, 600, ["the browser suite", "2560 MB"]),
])
def test_past_the_deadline_it_starts_under_a_bound_and_says_what_was_short(
        wait, capsys, selection, workers, host, cgroup, hold, bound, said):
    """Refusing guarantees no verdict; a bounded run can still give one. The bound is in the unit
    the watchdog reads — what is free PLUS what the cgroup already holds — and the message names
    the selection, its price and the resource, so nobody hunts a leak in the candidate."""
    assert wait(selection, workers, host=[host], cgroup=[cgroup], hold=hold) == (bound, 30)
    message = capsys.readouterr().err
    assert "STARTING IT ANYWAY" in message
    assert [s for s in said if s not in message] == [], message


def test_every_priced_selection_has_words_for_its_message():
    assert set(memgate.SELECTION_PROSE) == set(memgate.NEED_MB)
    assert memgate.prose_for("fast", 4) == "the fast suite at 4 xdist workers"


@pytest.mark.parametrize("selection", ["fast", "serial"])
def test_a_session_in_this_container_is_bound_by_host_and_cgroup_alike(selection):
    assert dict(memgate.readings_for(selection, lambda: 2413, lambda: 4040)) == {
        "host memory": 2413, "this container's cgroup": 4040}


# ---- what the readers read ----------------------------------------------------------------

def test_cgroup_headroom_counts_what_is_held_never_the_cache(tmp_path):
    """`memory.current` includes page cache the kernel drops at the limit; the headroom is the
    ceiling minus anon and swapped pages, and there is none to read without a numeric ceiling."""
    (tmp_path / "memory.max").write_text("5368709120\n")
    (tmp_path / "memory.stat").write_text("anon 1073741824\nfile 4000000000\n")
    (tmp_path / "memory.swap.current").write_text("536870912\n")
    assert memgate.cgroup_headroom_mb(tmp_path) == 3584
    (tmp_path / "memory.max").write_text("max\n")
    assert memgate.cgroup_headroom_mb(tmp_path) is None
    assert memgate.cgroup_headroom_mb(tmp_path / "missing") is None


def test_the_host_reading_is_meminfos_available_memory_or_nothing(tmp_path):
    assert memgate.available_mb(tmp_path / "missing") is None
    (tmp_path / "meminfo").write_text("MemTotal: 100 kB\nMemAvailable:  4194304 kB\n")
    assert memgate.available_mb(tmp_path / "meminfo") == 4096


# ---- who may wait -------------------------------------------------------------------------

@pytest.mark.parametrize(("carries", "charged"), [
    pytest.param({"pluginmanager": object()}, [("fast", 3)], id="controller"),
    pytest.param({"pluginmanager": object(), "workerinput": {}}, [], id="worker"),
    pytest.param({}, [], id="unit-test-stub"),
])
def test_only_a_real_controller_waits_and_it_is_charged_its_own_worker_count(
        monkeypatch, carries, charged):
    """A stub that reached the wait would block for the test timeout inside the release gate,
    which holds the box-wide lock while it does."""
    waits: list[tuple[str, int]] = []
    monkeypatch.setattr(memgate, "wait_for_memory",
                        lambda selection, workers=0, **_k: waits.append((selection, workers)))
    session_hooks.configure(_config(numprocesses=3, **carries))
    assert waits == charged
