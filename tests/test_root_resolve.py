"""Resolving many filesystem roots at once (`rootresolve`), and the guard that reads them. A root on a network mount costs a round trip to resolve, so asking serially makes a config's roots additive — these tests pin that the resolutions really do OVERLAP (a serial implementation cannot pass the barrier test), that a path which cannot be resolved maps to itself instead of costing the answers about its siblings, and that the credential-store guard answers exactly as it did before the batching, symlinked store included."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from rsched.core import rootresolve
from rsched.permissions import entities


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
    """The whole point, and the one claim a serial implementation would fail. Each resolution
    waits on a barrier that only releases once ALL of them have arrived: if they ran in
    sequence the first would wait forever and the barrier would time out.
    """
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
    with it, so an unresolvable path answers AS ITSELF — the same answer the sequential code
    gave for it.
    """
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
    """Deduplication is not what makes this fast — measured, the repeats cost 2 ms of 459 — but
    resolving the same root twice in one batch is work with no answer of its own.
    """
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


# ---- the guard that reads them, which must answer exactly as before ----------------------

def test_a_folder_grant_naming_a_store_is_still_caught_in_a_list(tmp_path, monkeypatch):
    store = tmp_path / "creds"
    store.mkdir()
    monkeypatch.setattr(entities, "never_grantable_stores", lambda: (str(store),))
    entities._GUARDED.clear()

    guarded = entities.guarded_roots([str(tmp_path / "ordinary"), str(store)])

    assert guarded == [str(store)]


def test_a_grant_reaching_a_store_only_through_a_symlink_is_caught_in_a_list(tmp_path,
                                                                            monkeypatch):
    """The reason the resolved spelling is compared at all: a root at `/tmp/x` pointing at a
    credential store mounts the store, because the jail compiles a grant by OPENING it. The
    batching must not lose that — it is the one thing a cheaper implementation would drop.
    """
    store = tmp_path / "creds"
    store.mkdir()
    link = tmp_path / "innocent"
    link.symlink_to(store)
    monkeypatch.setattr(entities, "never_grantable_stores", lambda: (str(store),))
    entities._GUARDED.clear()

    assert entities.guarded_roots([str(link)]) == [str(link)]


def test_a_clean_list_is_empty_and_a_non_list_is_too(tmp_path, monkeypatch):
    monkeypatch.setattr(entities, "never_grantable_stores", lambda: (str(tmp_path / "creds"),))
    entities._GUARDED.clear()

    assert entities.guarded_roots([str(tmp_path / "a"), str(tmp_path / "b")]) == []
    assert entities.guarded_roots("not a list") == []
    assert entities.guarded_roots(None) == []


def test_a_list_holding_junk_entries_skips_them_rather_than_raising(tmp_path, monkeypatch):
    """The input is whatever a routine.yaml or a PATCH carried, so a number or a dict among
    the roots is a config problem the loader reports elsewhere — never an exception here.
    """
    store = tmp_path / "creds"
    store.mkdir()
    monkeypatch.setattr(entities, "never_grantable_stores", lambda: (str(store),))
    entities._GUARDED.clear()

    assert entities.guarded_roots([7, {"a": 1}, None, str(store)]) == [str(store)]


def test_resolving_a_list_of_roots_is_not_slower_than_the_slowest_one(monkeypatch):
    """The performance claim as a test rather than as prose: four roots that each take 60 ms to
    resolve must finish in well under the 240 ms a serial pass would cost.
    """
    delay = 0.06
    paths = [Path(f"/nonexistent/slow-{n}") for n in range(4)]

    def slow(self):
        time.sleep(delay)
        return Path(f"{self}-r")

    monkeypatch.setattr(Path, "resolve", slow)

    began = time.perf_counter()
    rootresolve.resolve_many(paths)
    elapsed = time.perf_counter() - began

    assert elapsed < delay * len(paths) * 0.6, f"{elapsed:.3f}s suggests a serial pass"
