"""Many filesystem roots resolved at once: each path maps to what the kernel would open, the
resolutions overlap on a bounded pool, and one that cannot be resolved answers as itself.
"""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from rsched.core import rootresolve


def test_every_path_is_mapped_to_what_the_kernel_would_open(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)
    plain = tmp_path / "plain"
    plain.mkdir()

    out = rootresolve.resolve_many([link, plain])

    assert out[link] == real.resolve()
    assert out[plain] == plain.resolve()


def test_the_resolutions_actually_overlap_rather_than_running_one_after_another(monkeypatch):
    """The one claim a serial implementation would fail: a config's roots on a network mount
    cost one round trip together, not one each. Each resolution waits on a barrier that releases
    once ALL have arrived, so in sequence the first would time out."""
    paths = [Path(f"/nonexistent/root-{n}") for n in range(4)]
    barrier = threading.Barrier(len(paths), timeout=10)

    def blocking(self):
        barrier.wait()
        return Path(f"{self}-resolved")

    monkeypatch.setattr(Path, "resolve", blocking)

    out = rootresolve.resolve_many(paths)

    assert [str(out[p]) for p in paths] == [f"{p}-resolved" for p in paths]


def test_one_path_takes_the_direct_route_and_starts_no_pool(tmp_path, monkeypatch):
    """The common case must not pay for the uncommon one: a single root is resolved on the
    calling thread, which a pool would only add latency to.
    """
    started: list[str] = []
    monkeypatch.setattr(rootresolve, "ThreadPoolExecutor",
                        lambda *a, **k: started.append("pool") or pytest.fail("pool started"))

    out = rootresolve.resolve_many([tmp_path])

    assert out[tmp_path] == tmp_path.resolve()
    assert started == []


def test_a_path_that_cannot_be_resolved_maps_to_itself_and_costs_no_sibling(tmp_path,
                                                                            monkeypatch):
    """A dead network mount among a routine's roots must not take the answers about the others
    with it, so an unresolvable path answers AS ITSELF."""
    dead = Path("/nonexistent/dead")
    alive = tmp_path
    real_resolve = Path.resolve

    def selective(self, *a, **k):
        if self == dead:
            raise OSError("stale file handle")
        return real_resolve(self, *a, **k)

    monkeypatch.setattr(Path, "resolve", selective)

    out = rootresolve.resolve_many([dead, alive])

    assert out[dead] == dead
    assert out[alive] == real_resolve(alive)


def test_an_empty_list_asks_nothing(monkeypatch):
    monkeypatch.setattr(rootresolve, "ThreadPoolExecutor",
                        lambda *a, **k: pytest.fail("pool started for no paths"))
    assert rootresolve.resolve_many([]) == {}


def test_a_repeated_path_is_resolved_once(tmp_path, monkeypatch):
    """Resolving the same root twice in one batch is work with no answer of its own."""
    twice = tmp_path / "twice"
    once = tmp_path / "once"
    calls: list[str] = []
    real_resolve = Path.resolve

    def counting(self, *a, **k):
        calls.append(str(self))
        return real_resolve(self, *a, **k)

    monkeypatch.setattr(Path, "resolve", counting)

    out = rootresolve.resolve_many([twice, twice, once])

    assert calls.count(str(twice)) == 1
    assert set(out) == {twice, once}


def test_the_pool_is_bounded_however_many_roots_a_config_grants(monkeypatch):
    """A thread per root would make a generous config a thread storm; the width is chosen for
    overlapping network waits, not for the number of roots someone wrote down.
    """
    seen: dict[str, int] = {}

    class Recording:
        def __init__(self, *, max_workers, **kw):
            seen["max_workers"] = max_workers

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def map(self, fn, items, **kw):
            return [fn(i) for i in items]

    monkeypatch.setattr(rootresolve, "ThreadPoolExecutor", Recording)

    rootresolve.resolve_many([Path(f"/nonexistent/{n}") for n in range(40)])

    assert seen["max_workers"] == rootresolve.MAX_PARALLEL
