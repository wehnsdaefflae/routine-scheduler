"""A catalog entry reads its runs only when they are asked for, and no more of them than the question needs:
what every poll of every tab costs is decided here."""

import json
import shutil

import pytest

from helpers import tmp_server
from rsched.core.paths import atomic_write_json
from rsched.runs import registry
from run_builders import mk_run


def _mk_run(d, ts, state="finished", summary=""):
    return mk_run(d, ts, state, pid=999999, usage={"in": 5, "out": 2}, summary=summary,
                  transcript=[{"type": "header"}])


RUNS = ["20260706-070000", "20260707-070000", "20260708-070000"]


@pytest.fixture
def reads(monkeypatch) -> list[str]:
    """The run folders really read, in order, from an empty memo on."""
    read: list[str] = []
    real = registry._read_run_fresh
    monkeypatch.setattr(registry, "_read_run_fresh",
                        lambda run_dir, slug: read.append(run_dir.name) or real(run_dir, slug))
    registry._run_memo.clear()
    return read


@pytest.fixture
def alpha(make_routine):
    """A routine with three runs."""
    d = make_routine(slug="alpha")
    for ts in RUNS:
        _mk_run(d, ts)
    return d


def _entry(tmp_path):
    return registry.scan(tmp_server(tmp_path))["alpha"]


def test_a_scan_reads_no_run_until_they_are_asked_for(tmp_path, alpha, reads):
    """Then each once, and the entry keeps the one list it read."""
    entry = _entry(tmp_path)
    assert (entry.cfg.slug, reads) == ("alpha", [])
    assert [r.ts for r in entry.runs] == RUNS[::-1]
    assert entry.runs is entry.runs
    assert sorted(reads) == RUNS


def test_the_newest_run_is_found_by_its_name(tmp_path, alpha, reads):
    """The question most readers have, and the others are never read for it."""
    entry = _entry(tmp_path)
    last = entry.last_run
    assert last.ts == RUNS[-1]
    assert entry.last_run is last
    assert reads == RUNS[-1:]


def test_the_newest_run_and_the_first_of_the_list_are_the_same(tmp_path, alpha):
    """Whichever is asked for first."""
    first, second = _entry(tmp_path), _entry(tmp_path)
    assert first.runs[0].ts == first.last_run.ts == RUNS[-1]
    assert second.last_run.ts == second.runs[0].ts == RUNS[-1]


def test_a_routine_that_never_ran_is_asked_once(tmp_path, make_routine, monkeypatch):
    """None is an answer. One read as "not asked yet" would walk its folder at every poll."""
    d = make_routine(slug="alpha")
    entry = _entry(tmp_path)
    assert list(registry.runs_newest_first(d, "alpha")) == []
    assert (entry.last_run, entry.active_run) == (None, None)
    _mk_run(d, RUNS[0])
    assert (entry.last_run, entry.active_run) == (None, None)


def test_a_new_scan_sees_a_run_that_changed(tmp_path, alpha):
    """An entry keeps its list, the next one its own: a finished run would read as running for as long as
    the daemon lives."""
    assert _entry(tmp_path).runs[0].state == "finished"
    path = alpha / "runs" / RUNS[-1] / "status.json"
    atomic_write_json(path, {**json.loads(path.read_text(encoding="utf-8")), "state": "failed"})
    assert _entry(tmp_path).runs[0].state == "failed"


def test_a_run_that_was_deleted_leaves_the_memo(alpha):
    """Retention removes some every night, and the listing is what notices."""
    registry._run_memo.clear()
    assert len(registry.run_index(alpha, "alpha")) == 3
    old = alpha / "runs" / RUNS[0]
    assert str(old) in registry._run_memo
    shutil.rmtree(old)
    assert [r.ts for r in registry.run_index(alpha, "alpha")] == RUNS[:0:-1]
    assert str(old) not in registry._run_memo


def test_a_run_named_by_a_record_is_read_alone(alpha, reads):
    """One that is gone, and a record that names none, is None."""
    assert registry.run_at(alpha, "alpha", RUNS[1]).ts == RUNS[1]
    assert reads == [RUNS[1]]
    assert registry.run_at(alpha, "alpha", "20260101-000000") is None
    assert registry.run_at(alpha, "alpha", "") is None


@pytest.mark.parametrize("junk", ["..", "../..", f"{RUNS[0]}/../../..", ".control", "not-a-ts"])
def test_a_name_that_is_no_runs_is_not_joined_to_a_path(alpha, junk):
    """It comes out of a stored record."""
    assert registry.run_at(alpha, "alpha", junk) is None


def test_the_runs_are_read_as_far_as_the_reader_goes(alpha, reads):
    """One read for each that is taken, and none for the listing."""
    runs = registry.runs_newest_first(alpha, "alpha")
    assert reads == []
    assert (next(runs).ts, reads) == (RUNS[2], [RUNS[2]])
    assert [r.ts for r in runs] == RUNS[1::-1]
    assert reads == RUNS[::-1]


def test_a_run_is_handed_out_as_a_copy(tmp_path, alpha):
    """What one reader does to it never reaches the next."""
    _entry(tmp_path).runs[0].usage["out"] = 999_999
    assert _entry(tmp_path).runs[0].usage == {"in": 5, "out": 2}
