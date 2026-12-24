"""The run index is read on FIRST ACCESS, not when a catalog entry is built (F1049) — these pin
that the laziness is real, that what a caller gets when it DOES ask is unchanged, and that both
prunes still dispose of a routine's runs.
"""

import json

from helpers import tmp_server
from rsched.core.paths import atomic_write_json
from rsched.runs import registry, runindex
from run_builders import mk_run


def _mk_run(d, ts, state="finished", summary=""):
    return mk_run(d, ts, state, pid=999999, usage={"in": 5, "out": 2}, summary=summary,
                  transcript=[{"type": "header"}])


def _count_reads(monkeypatch) -> list[str]:
    """Every run dir `run_index` actually read, in order."""
    reads: list[str] = []
    real = runindex._read_run_fresh

    def counting(run_dir, slug):
        reads.append(str(run_dir))
        return real(run_dir, slug)

    monkeypatch.setattr(runindex, "_read_run_fresh", counting)
    return reads


def test_a_scan_reads_no_run_until_runs_is_asked_for(make_routine, tmp_path, monkeypatch):
    """The whole point of the item: cataloguing a home must not cost a run read. `/api/status`
    builds `meta_routines` out of `cfg.tags` and `cfg.enabled` and touches no run — eagerly, it
    still paid two stats and a deep copy per run dir, on every poll of every open tab.
    """
    d = make_routine(slug="lazy")
    for ts in ("20260706-070000", "20260707-070000", "20260708-070000"):
        _mk_run(d, ts)
    server = tmp_server(tmp_path, create=False)
    runindex._run_memo.clear()
    reads = _count_reads(monkeypatch)

    entry = registry.scan(server)["lazy"]
    assert reads == [], "scanning a home must read no run"
    assert entry.cfg.slug == "lazy"      # the catalog answers without one

    assert [r.ts for r in entry.runs] == ["20260708-070000", "20260707-070000",
                                          "20260706-070000"]
    assert len(reads) == 3, "asking for .runs reads exactly the routine's own runs"


def test_runs_is_read_once_per_entry_and_stays_stable(make_routine, tmp_path, monkeypatch):
    """A property that re-read on every access would hand `/api/routines` (50 rows) and the
    run tail a fresh walk per read. One read per entry, and the SAME list back.
    """
    d = make_routine(slug="once")
    _mk_run(d, "20260706-070000")
    server = tmp_server(tmp_path, create=False)
    runindex._run_memo.clear()
    entry = registry.scan(server)["once"]
    reads = _count_reads(monkeypatch)

    first, second = entry.runs, entry.runs
    assert first is second and len(reads) == 1
    assert entry.last_run is not None and entry.last_run.ts == "20260706-070000"


def test_a_fresh_scan_still_sees_a_run_that_changed(make_routine, tmp_path):
    """Laziness defers the read; it must never cache ACROSS scans. A stale `.runs` would make
    the console show a finished run as running for as long as the daemon lived.
    """
    d = make_routine(slug="fresh")
    run_dir = _mk_run(d, "20260707-070000", "running")
    server = tmp_server(tmp_path, create=False)
    assert registry.scan(server)["fresh"].runs[0].state == "running"

    status = json.loads((run_dir / "status.json").read_text(encoding="utf-8"))
    status["state"] = "finished"
    atomic_write_json(run_dir / "status.json", status)
    assert registry.scan(server)["fresh"].runs[0].state == "finished"


def test_run_index_prunes_the_run_dirs_that_are_gone(make_routine, tmp_path):
    """A LIVE routine's own vanished run dirs (retention deletes them nightly) are pruned by
    the listing `run_index` already makes — `scan`'s prune cannot see them any more, because
    it keys on the routine dir precisely so that it need not read a run to prune one.
    """
    import shutil as sh

    d = make_routine(slug="pruned")
    old = _mk_run(d, "20260706-070000")
    _mk_run(d, "20260707-070000")
    runindex._run_memo.clear()
    assert len(runindex.run_index(d, "pruned")) == 2
    assert str(old) in runindex._run_memo

    sh.rmtree(old)
    assert [r.ts for r in runindex.run_index(d, "pruned")] == ["20260707-070000"]
    assert str(old) not in runindex._run_memo, "a deleted run dir must leave the memo"


def test_last_run_reads_one_run_not_the_whole_index(make_routine, tmp_path, monkeypatch):
    """`last_run`/`active_run` is what MOST consumers of an entry want — the routine cards, the
    detached manager, and `/api/questions` asking every routine whether its live run holds a
    blocking question. Answering it used to read the entire index: 732 run reads for 33
    answers on this instance.
    """
    d = make_routine(slug="newest")
    for ts in ("20260706-070000", "20260707-070000", "20260708-070000"):
        _mk_run(d, ts)
    server = tmp_server(tmp_path, create=False)
    runindex._run_memo.clear()
    entry = registry.scan(server)["newest"]
    reads = _count_reads(monkeypatch)

    last = entry.last_run
    assert last is not None and last.ts == "20260708-070000"
    assert len(reads) == 1, "the newest run is found by NAME; the others are never read"
    assert entry.last_run is last, "and it is not re-read on the next ask"


def test_last_run_agrees_with_the_index_once_the_index_is_read(make_routine, tmp_path):
    """Two readings of "which run is newest" must never disagree. Once `.runs` has been read,
    `last_run` answers from that list rather than from its own cache.
    """
    d = make_routine(slug="agree")
    for ts in ("20260706-070000", "20260708-070000"):
        _mk_run(d, ts)
    server = tmp_server(tmp_path, create=False)

    entry = registry.scan(server)["agree"]
    assert entry.runs[0].ts == entry.last_run.ts == "20260708-070000"
    other = registry.scan(server)["agree"]
    assert other.last_run.ts == other.runs[0].ts == "20260708-070000"


def test_a_routine_that_never_ran_answers_none_without_re_reading(make_routine, tmp_path,
                                                                  monkeypatch):
    """None is a real answer here, so it cannot double as "not asked yet": a cache that read
    the dir again on every ask would put the walk back on every poll of a fresh instance.
    """
    make_routine(slug="never")
    server = tmp_server(tmp_path, create=False)
    entry = registry.scan(server)["never"]
    assert entry.last_run is None and entry.active_run is None
    assert entry.runs == []


def test_run_at_reads_the_one_run_a_record_names(make_routine, tmp_path, monkeypatch):
    """A deferred question carries the run-ts it was filed from, and the Decisions page links
    it back to that run. The link used to be a ts→run map of the whole index.
    """
    d = make_routine(slug="byts")
    for ts in ("20260706-070000", "20260707-070000", "20260708-070000"):
        _mk_run(d, ts, "finished")
    runindex._run_memo.clear()
    reads = _count_reads(monkeypatch)

    run = runindex.run_at(d, "byts", "20260707-070000")
    assert run is not None and run.ts == "20260707-070000"
    assert len(reads) == 1

    assert runindex.run_at(d, "byts", "20260101-000000") is None   # a pruned run dir
    assert runindex.run_at(d, "byts", "") is None                  # a record with no ts


def test_run_at_refuses_a_ts_that_is_not_a_run_ts(make_routine):
    """`ts` arrives from a stored record and is joined onto a path, so it is validated rather
    than trusted — the same reason `registry.info` checks the slug it is handed.
    """
    d = make_routine(slug="hostile")
    _mk_run(d, "20260706-070000")
    for junk in ("..", "../..", "20260706-070000/../../..", ".control", "not-a-ts"):
        assert runindex.run_at(d, "hostile", junk) is None


def test_runs_newest_first_reads_only_as_far_as_the_caller_goes(make_routine, monkeypatch):
    """The Messages page scans from the newest until a run carries a finish summary and stops —
    usually at the first or second. Reading a run reads its `result.md`, which is prose and the
    larger half of what cataloguing a runs/ tree costs, so the reads are deferred to the yield.
    """
    d = make_routine(slug="lazyiter")
    for ts in ("20260706-070000", "20260707-070000", "20260708-070000"):
        _mk_run(d, ts)
    runindex._run_memo.clear()
    reads = _count_reads(monkeypatch)

    it = runindex.runs_newest_first(d, "lazyiter")
    assert reads == [], "listing the dir must read no run"
    assert next(it).ts == "20260708-070000"
    assert len(reads) == 1, "one yield, one read"
    assert [r.ts for r in it] == ["20260707-070000", "20260706-070000"]
    assert len(reads) == 3, "and consuming the rest costs exactly the rest"


def test_runs_newest_first_is_empty_for_a_routine_that_never_ran(make_routine):
    """No runs/ dir at all is an empty iteration, not an OSError — the same answer `run_index`
    gives, because a fresh routine is ordinary and not a failure.
    """
    d = make_routine(slug="noruns")
    assert list(runindex.runs_newest_first(d, "noruns")) == []


def test_the_summary_row_stops_at_the_first_run_that_carries_one(make_routine, tmp_path,
                                                                 monkeypatch):
    """`summaries.build` is what `/api/items` serves and it wants one row per routine: the
    newest run that actually has a finish message. It used to take the whole index per routine.
    """
    from rsched.readmodels.items import summaries

    d = make_routine(slug="talks")
    _mk_run(d, "20260706-070000", summary="the older one")
    _mk_run(d, "20260707-070000", summary="what it last told you")
    _mk_run(d, "20260708-070000", state="running")        # no finish message yet
    server = tmp_server(tmp_path, create=False)
    runindex._run_memo.clear()
    reads = _count_reads(monkeypatch)

    [row] = summaries.build(server)
    assert row["id"] == "talks:20260707-070000" and row["detail"] == "what it last told you"
    assert len(reads) == 2, "the running run, then the one with the summary — and no further"


def test_the_summary_row_falls_back_to_the_newest_run_of_any_state(make_routine, tmp_path):
    """A routine whose runs carry no summary at all still gets a row, dated by its newest run —
    the fallback the lazy scan has to preserve, since it can only know it after the last yield.
    """
    from rsched.readmodels.items import summaries

    d = make_routine(slug="silent")
    _mk_run(d, "20260706-070000", state="failed")
    _mk_run(d, "20260708-070000", state="failed")
    server = tmp_server(tmp_path, create=False)

    [row] = summaries.build(server)
    assert row["id"] == "silent:20260708-070000"


def test_the_runs_the_catalog_hands_out_are_copies(make_routine, tmp_path):
    """Unchanged contract: a consumer mutating what it got must not poison the next scan.
    The lazy read goes through the same `read_run`, which copies — a property returning the
    memoized object itself would have been a silent regression of that.
    """
    d = make_routine(slug="copies")
    _mk_run(d, "20260707-070000", "running")
    server = tmp_server(tmp_path, create=False)

    registry.scan(server)["copies"].runs[0].usage["out"] = 999_999
    assert registry.scan(server)["copies"].runs[0].usage == {"in": 5, "out": 2}
